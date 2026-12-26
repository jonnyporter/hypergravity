"""The numbers on the worker page and the sessions under them."""

from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_workers_api import _make_app


def test_record_and_deleted_sessions(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path)
    with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}) as mac:
        async def record() -> None:
            for index in range(2):
                await app.state.agent.outcomes.finish_run(
                    session_id=f"gone-{index}", run_id=f"run-{index}", agent_id="claude",
                    project_path=str(tmp_path), model_id="claude-sonnet-4", tokens_in=150,
                    tokens_cached=110, tokens_out=10, outcome="completed",
                )

        assert mac.portal is not None
        mac.portal.call(record)
        page = mac.get("/api/workers", params={"path": str(tmp_path)}).json()
        claude = next(agent for agent in page["agents"] if agent["id"] == "claude")
        assert claude["record"]["sessions"] == 2
        assert claude["cost"]["tokens_cached"] == 220
        query = {"agent": "claude", "limit": 1, "path": str(tmp_path)}
        first = mac.get("/api/workers/runs", params=query).json()
        assert first["has_more"] and first["total"] == 2
        assert first["runs"][0]["deleted"]
        second = mac.get("/api/workers/runs", params=query | {"offset": 1}).json()
        assert not second["has_more"]
        assert second["runs"][0]["session_id"] != first["runs"][0]["session_id"]
        assert mac.get("/api/workers/runs", params={"agent": "codex"}).json()["runs"] == []
        assert mac.get("/api/workers/runs", params={"limit": 0}).status_code == 422
