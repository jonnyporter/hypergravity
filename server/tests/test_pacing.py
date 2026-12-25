"""Decisions and forecasts use only what the worker has already reported."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from hypergravity_server.pacing import Limit, Pacer, Piece, Reading, Result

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


SMALL = Piece("one", "editor", "fix", "small")
HARD = Piece("two", "editor", "fix", "large", waiting=True)


def test_save_both_limits_for_larger_work_and_spend_the_surplus() -> None:
    pacer = Pacer(None)
    pacer.saw("claude", [Limit("5 hours", 0.92, 500), Limit("Week", 0.15, 2 * HOUR)], 0)
    save = pacer.advise(SMALL, 0)
    assert (save.worker, save.why, save.account) == ("local", "reserve", "claude")
    assert save.limit and save.limit.left == pytest.approx(0.08)
    assert save.others == ("claude",)
    pacer.saw("claude", [Limit("5 hours", 0.6, 5 * HOUR)], 500)
    assert pacer.advise(SMALL, 500).worker == "local"
    assert pacer.advise(HARD, 500).worker == "claude"
    assert pacer.advise(replace(SMALL, files=("a",) * 8, waiting=True), 500).worker == "claude"
    expiring = pacer.advise(SMALL, 4.5 * HOUR)
    assert (expiring.worker, expiring.why) == ("claude", "expiring")
    pacer.saw("claude", [Limit("Week", 0.95, WEEK)], 4.5 * HOUR)
    assert pacer.advise(SMALL, 4.5 * HOUR).worker == "local"
    assert pacer.advise(HARD, 4.5 * HOUR).worker == "claude"


def test_wait_only_if_nobody_can_go_and_until_a_whole_account_is_free() -> None:
    pacer = Pacer(None, local=())
    assert pacer.advise(HARD, 0).why == "unavailable"
    pacer.saw("a", [Limit("5 hours", 1, 100), Limit("Week", 1, 800)], 0)
    pacer.saw("b", [Limit("5 hours", 1, 200)], 0)
    wait = pacer.advise(HARD, 0)
    assert wait.why == "wait" and wait.worker is None and wait.wait_until == 200
    assert pacer.advise(HARD, 200).worker == "b"
    assert pacer.advise(replace(HARD, choice="a"), 0).worker == "a"
    pacer.saw("a", [Limit("5 hours", 0.1, 1000), Limit("Week", 0.99, 800)], 50)
    assert pacer.advise(SMALL, 50).why == "wait"  # One point could just be rounding.
    pacer.saw("a", [Limit("Week", 0.4, WEEK)], 60)
    assert pacer.advise(SMALL, 60).worker == "a"


def test_what_reached_main_can_change_later(tmp_path: Path) -> None:
    path = tmp_path / "pacer.json"
    pacer = Pacer(path, local=("mac", "other"))
    assert pacer.advise(SMALL, 0).worker == "mac"
    preferred = replace(SMALL, choice="other")
    assert pacer.advise(preferred, 0).worker == "other"
    pacer.ended(preferred, Result("other", True))
    pacer.ended(preferred, Result("other", True))
    assert Pacer(path, local=("mac", "other")).advise(SMALL, 0).worker == "other"
    assert pacer.advise(SMALL, 0).examples == 1
    assert pacer.advise(HARD, 0).worker == "mac"
    pacer.ended(preferred, Result("other", True, undone=True))
    assert pacer.advise(SMALL, 0).worker == "mac"
    pacer = Pacer(None, local=("mac", "other"))
    for result in (Result("mac", True, rounds=6), Result("mac", True, checks=False),
                   Result("mac", False, given_up=True)):
        pacer.ended(SMALL, result)
        assert pacer.advise(SMALL, 0).worker == "other"


def test_learn_cost_without_charging_resets_or_a_whole_outside_jump(tmp_path: Path) -> None:
    path = tmp_path / "pacer.json"
    pacer = Pacer(path)
    start = Reading(0, [Limit("5 hours", 0, 500)])
    end = Reading(10, [Limit("5 hours", 0.8, 500)])
    pacer.used("a", SMALL, start, end, 10)
    pacer.used("a", SMALL, end, None, 10)
    window, = Pacer(path).outlook("a", 30).windows
    assert 0.1 < window.left < 0.15
    assert window.confidence == "low"
    pacer.used("a", SMALL, end, Reading(505, [Limit("5 hours", 0.1, 2000)]), 10)
    pacer.used("a", SMALL, None, None, 10)
    fresh, = pacer.outlook("a", 510).windows
    assert fresh.left == pytest.approx(window.left + 0.7)


def test_a_race_requires_evidence_and_a_fast_free_second_worker() -> None:
    pacer = Pacer(None, subscriptions=("paid",))
    race = replace(HARD, can_race=True)
    assert pacer.advise(race, 0).race_with is None
    for i in range(5):
        piece = replace(HARD, id=str(i))
        for worker, seconds in (("paid", 100), ("local", 60)):
            pacer.used(worker, piece, None, None, seconds)
            pacer.ended(piece, Result(worker, i < (3 if worker == "paid" else 5)))
    assert pacer.advise(HARD, 0).race_with is None
    assert pacer.advise(replace(race, waiting=False), 0).race_with is None
    assert pacer.advise(replace(race, choice="paid"), 0).race_with is None
    assert pacer.advise(race, 0).race_with == "local"
