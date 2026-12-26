"""Race comparisons use recorded usage even when the worker is no longer selected."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.test_races import _git_config, _race_body, _set_agent, _stub_start, client, repo  # noqa: F401


def test_compare_recorded_cost(client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    app = client.app
    _set_agent(app, "codex", "Codex")
    _set_agent(app, "claude", "Claude Code")
    _stub_start(app, monkeypatch)
    race = client.post("/api/races", json=_race_body(repo)).json()
    claude = next(item for item in race["entries"] if item["agent_id"] == "claude")

    async def finish() -> float:
        ledger = app.state.agent.outcomes
        await ledger.finish_run(
            session_id=claude["session_id"], run_id="first", agent_id="claude", model_id="claude-sonnet-4",
            project_path=str(repo), tokens_in=5000, tokens_out=300, outcome="completed",
            five_hour_share=0.06, weekly_share=0.015,
        )
        record = await ledger.record_for("claude")
        assert record.median_five_hour_share == 0.06
        assert record.median_weekly_share == 0.015
        return (await ledger.session_cost(claude["session_id"]))["estimated_usd"]

    assert client.portal is not None
    cost = client.portal.call(finish)
    assert cost > 0
    comparison = client.get(f"/api/races/{race['id']}").json()
    by_agent = {e["agent_id"]: e["estimated_usd"] for e in comparison["entries"]}
    assert by_agent == {"claude": cost, "codex": None}
    shares = {e["agent_id"]: e["limit_share"] for e in comparison["entries"]}
    assert shares == {"claude": 0.06, "codex": None}
