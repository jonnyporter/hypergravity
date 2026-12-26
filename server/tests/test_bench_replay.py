"""The copier sees only the past. Only the bounds know what happens next."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bench"))
from replay import Gates, History, Result, bound, prices, replay  # noqa: E402


def test_costs_include_the_drop_above_sixteen() -> None:
    ms = prices("1=10,3=16,4=15")
    assert ms == [0, 10, 13, 16, 15]
    with pytest.raises(ValueError):
        prices("1=10,1=11")


def test_last_site_and_longest_site_exclude_future_tokens() -> None:
    history = History([7, 2, 3, 4, 5, 2, 3, 4, 8, 7, 2, 3, 4, 6, 7, 2, 3, 4])
    assert history.match(13, 3) == (4, 4)
    assert history.match(13, 3, latest=True) == (8, 3)
    assert history.match(13, 3, since=9) == (0, 0)
    assert history.match(13, 3, until=5) == (4, 4)


def test_replay_pays_for_wrong_rows_and_never_drafts_from_the_future() -> None:
    row = dict(prompt=[1, 2, 3, 4, 5, 6], ids=[1, 2, 3, 9, 7], limit=20, sure={"3": [9]})
    ms = prices("1=10,2=11,3=12,4=13")
    assert replay(row, "single", ms) == Result(40, 4)
    assert replay(row, "PLD", ms) == Result(43, 4)
    assert replay(row, "answer", ms) == Result(40, 4)
    # The match on [1, 2] predicts 3. The bonus token is 9, so the rule at 3 is never consulted.
    assert replay(row, "grammar", ms) == Result(10 + 11 + 10, 3)
    row["sure"] = {"2": [3, 9]}
    assert replay(row, "grammar", ms) == Result(10 + 12, 2)


def test_perfect_copy_needs_a_source_and_a_bonus_row() -> None:
    ms = prices("1=10,2=11,3=12,4=13")
    history = History([1, 2, 3, 9, 1, 2, 7, 8])
    assert bound(history, 3, ms, any_token=False) == Result(22, 2)
    assert bound(history, 3, ms, any_token=True) == Result(13, 1)


def test_pld_recovers_on_a_repeated_tail() -> None:
    gates = Gates()
    for _ in range(5):
        gates.learn(5, 2)
    history = History([1, 2, 3] * 48)
    assert all(not gates.ready(history, at, at - 36) for at in range(45, 77))
    assert gates.ready(history, 77, 41)
