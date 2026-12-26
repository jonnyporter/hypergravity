"""A setting on the Mac and the runner that uses it."""

from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_workers_api import _make_app


def test_changed_threshold_reaches_the_runner(tmp_path: Path) -> None:
    app, cfg = _make_app(tmp_path)
    with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}) as mac:
        runner = app.state.agent
        assert runner.guard_settings().same_error_limit == 4
        update = mac.patch("/api/workers/settings", json={"guards": {"same_error_limit": 8}})
        assert update.json()["guards"]["same_error_limit"] == 8
        assert runner.guard_settings().same_error_limit == 8
