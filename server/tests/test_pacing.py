"""Decisions and forecasts use only what the worker has already reported."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hypergravity_server.pacing import Limit, Pacer

HOUR = 3600
WEEK = 7 * 24 * HOUR


def test_forecast_counts_other_use_even_without_a_run(tmp_path: Path) -> None:
    path = tmp_path / "state" / "pacing.json"
    pacer = Pacer(path)
    for hour in range(1, 5):
        pacer.saw("claude", [
            Limit("5 hours", hour * 0.1, 5 * HOUR),
            Limit("Week", 0.8 + hour * 0.04, WEEK),
        ], hour * HOUR)
    forecast = pacer.outlook("claude", 4 * HOUR)
    short, week = forecast.windows
    assert short.left_at_reset == pytest.approx(0.5)
    assert short.runs_out_at is None
    assert short.confidence == "high"
    assert week == forecast.limiting
    assert forecast.left_at_reset == 0
    assert forecast.runs_out_at == pytest.approx(5 * HOUR)
    assert forecast.lasts_until == pytest.approx(5 * HOUR)
    assert Pacer(path).outlook("claude", 4 * HOUR) == forecast
    assert list(path.parent.iterdir()) == [path]
    assert json.loads(path.read_text())["version"] == 1


def test_reordered_readings_rounding_and_a_moved_deadline() -> None:
    pacer = Pacer(None)
    pacer.saw("codex", [Limit("Week", 0.81, WEEK)], 10)
    pacer.saw("codex", [Limit("Week", 0.80, WEEK)], 20)
    pacer.saw("codex", [Limit("Week", 0.99, WEEK)], 15)
    pacer.saw("codex", [Limit("Week", 0.81, WEEK + HOUR)], 30)
    moved, = pacer.outlook("codex", 30).windows
    assert moved.left == pytest.approx(0.19)
    assert moved.resets_at == WEEK + HOUR
    assert moved.confidence == "low"
    pacer.saw("codex", [Limit("Week", 0.02, 2 * WEEK)], 40)
    pacer.saw("codex", [Limit("Week", 1, WEEK)], 35)
    early, = pacer.outlook("codex", 40).windows
    assert early.left == 0.98
    assert early.runs_out_at is None
    assert early.confidence == "low"


def test_missing_expired_and_stale_readings() -> None:
    pacer = Pacer(None)
    assert pacer.outlook("local", 0).confidence == "high"
    assert pacer.outlook("codex", 0).confidence == "low"
    pacer.saw("codex", [Limit("Week", 0.11, WEEK), Limit("5 hours", 1, HOUR)], 0)
    pacer.saw("codex", [Limit("Week", 0.14, WEEK)], HOUR // 2)
    assert pacer.outlook("codex", 2000).runs_out_at == 2000
    pacer.saw("codex", [Limit("Week", float("nan")), Limit("5 hours", 1, HOUR)], HOUR)
    week, fresh = pacer.outlook("codex", 3 * HOUR).windows
    assert week.left == 0.86
    assert week.confidence == "low"
    assert fresh.left == 1
    assert fresh.left_at_reset is None
    assert fresh.confidence == "low"
    pacer.saw("other", [Limit("Limit", 0.55)], HOUR)
    assert pacer.outlook("other", HOUR).lasts_until is None
