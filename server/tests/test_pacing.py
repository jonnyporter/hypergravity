"""The rules one by one, and then whole months in eight different lives."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from statistics import mean
from typing import Any

import pytest

from hypergravity_server.pacing import Pacer, Piece
from months import HABITS, LIVES, month, play

NOW, HOUR, DAY = 1_800_000_000.0, 3600, 86400
SMALL, HARD = Piece(is_hard=False), Piece(is_hard=True)


def used(week: float, days: float, five: float = 0.0, hours: float | None = 2) -> list[dict[str, Any]]:
    """So much of the week is used, and it starts over in so many days."""
    return [
        {"name": "5 hours", "used": five, "resets_at": NOW + hours * HOUR if hours else None},
        {"name": "Week", "used": week, "resets_at": NOW + days * DAY},
    ]


@pytest.mark.parametrize(
    "readings, piece, worker, others, because, plan, days",
    [
        # Nobody has said anything yet, so it does not hold anything back.
        ({}, SMALL, "one", "two mac", "unknown", "one", None),
        ({}, HARD, "one", "two mac", "unknown", "one", None),
        ({"one": used(0.3, 5)}, SMALL, "one", "two mac", "plenty", "one", None),
        ({"one": used(0.95, 5)}, HARD, "one", "two mac", "hard", "one", None),
        # 40 % are left with 5 of 7 days to come. After 2.2 days it is even again.
        ({"one": used(0.6, 5)}, SMALL, "two", "mac one", "saving", "one", 2.2),
        ({"one": used(0.6, 5), "two": used(0.6, 5)}, SMALL, "mac", "one two", "saving", "one", 2.2),
        ({"one": used(0.6, 5), "two": used(0.6, 5)}, Piece(False, tried=("mac",)), "one", "two", "failed", "one", None),
        # A little behind is within what readings can be wrong by.
        ({"one": used(0.35, 5)}, SMALL, "one", "two mac", "plenty", "one", None),
        # Not a week, but a month, and 60 % with 20 of 30 days to come.
        ({"one": used(0.6, 20)}, SMALL, "two", "mac one", "saving", "one", 8),
        # Used up for the next hours or for days.
        ({"one": used(0.3, 5, five=1, hours=3)}, HARD, "two", "mac", "used up", "one", 3 / 24),
        ({"one": used(1, 5)}, SMALL, "two", "mac", "used up", "one", 5),
        ({"one": used(1, 5), "two": used(1, 2)}, SMALL, "mac", "", "used up", "two", 2),
        ({"one": used(1, 5), "two": used(1, 2)}, HARD, None, "mac", "used up", "two", 2),
        # The person chose, also what is used up or behind.
        ({"one": used(0.6, 5)}, Piece(False, "one"), "one", "two mac", "chosen", "one", None),
        ({"one": used(1, 5)}, Piece(True, "one"), "one", "two mac", "chosen", "one", 5),
        ({}, Piece(True, "mac"), "mac", "one two", "chosen", "mac", None),
    ],
)
def test_advice(readings: dict[str, Any], piece: Piece, worker: str | None, others: str, because: str, plan: str, days: float | None) -> None:
    pacer = Pacer()
    for name, limits in readings.items():
        pacer.saw(name, limits, NOW - 60)
    advice = pacer.advise(piece, ["one", "two"], ["mac"], NOW)
    assert (advice.worker, advice.others, advice.because, advice.plan) == (worker, tuple(others.split()), because, plan)
    assert advice.until == (pytest.approx(NOW + days * DAY) if days else None)
    assert (advice.outlook is None) == (plan not in readings)


def test_who_is_there() -> None:
    pacer = Pacer()
    for piece in (SMALL, HARD):
        assert (advice := pacer.advise(piece, [], ["mac"], NOW)).worker == "mac" and advice.because == "nothing"
        assert (advice := pacer.advise(piece, [], [], NOW)).worker is None and advice.because == "nothing"
    pacer.saw("one", used(0.6, 5), NOW)
    assert (advice := pacer.advise(SMALL, ["one"], [], NOW)).worker == "one" and advice.because == "nothing"


def test_a_new_start() -> None:
    pacer = Pacer()
    pacer.saw("one", used(0.9, 5), NOW)
    assert pacer.advise(SMALL, ["one"], ["mac"], NOW).worker == "mac"
    # It started over early, and a reading from before arrives after that.
    pacer.saw("one", used(0.02, 7), NOW + HOUR)
    pacer.saw("one", used(0.92, 5), NOW + HOUR / 2)
    assert pacer.advise(SMALL, ["one"], ["mac"], NOW + HOUR).worker == "one"
    # Nobody has read it for eight days.
    pacer.saw("one", used(1, 5), NOW + 2 * HOUR)
    look = pacer.outlook("one", NOW + 8 * DAY)
    assert look and look.left == 1 and look.used_up_until is None and look.resets_at == NOW + 12 * DAY and look.seen_at == NOW + 2 * HOUR


def test_it_saves_until_it_is_even_again() -> None:
    pacer = Pacer()
    pacer.saw("one", used(0.36, 5), NOW)
    assert pacer.advise(SMALL, ["one"], ["mac"], NOW).worker == "one"
    pacer.saw("one", used(0.4, 5), NOW)
    assert pacer.advise(SMALL, ["one"], ["mac"], NOW).until == pytest.approx(NOW + 0.8 * DAY)
    assert pacer.advise(SMALL, ["one"], ["mac"], NOW + 0.79 * DAY).worker == "mac"
    assert pacer.advise(SMALL, ["one"], ["mac"], NOW + 0.81 * DAY).worker == "one"


def test_a_limit_in_the_middle_of_the_work() -> None:
    pacer = Pacer()
    pacer.saw("one", used(0.3, 5, five=0.8), NOW)
    pacer.said_no("one", NOW + 3 * HOUR, NOW)
    assert pacer.advise(HARD, ["one"], ["mac"], NOW).until == NOW + 3 * HOUR
    assert pacer.advise(HARD, ["one"], ["mac"], NOW + 3 * HOUR).worker == "one"
    # It did not say until when. The first one that starts over can be it.
    pacer.said_no("one", None, NOW)
    assert pacer.advise(HARD, ["one"], ["mac"], NOW).until == NOW + 2 * HOUR
    pacer.saw("one", used(0.31, 5, five=0, hours=None), NOW + HOUR)
    assert pacer.advise(HARD, ["one"], ["mac"], NOW + HOUR).worker == "one"
    pacer.said_no("two", None, NOW)
    assert pacer.advise(HARD, ["two"], [], NOW).until == NOW + HOUR


def test_whether_it_lasts() -> None:
    pacer = Pacer()
    assert pacer.outlook("one", NOW) is None
    # Half of it is gone after two days, so the other half would be gone after two more.
    pacer.saw("one", used(0.5, 5), NOW)
    look = pacer.outlook("one", NOW)
    assert look and look.left == 0.5 and look.to_come == pytest.approx(5 / 7) and look.runs_out_at == pytest.approx(NOW + 2 * DAY)
    # The first day says nothing about the others, and less than the pace of the week would last.
    pacer.saw("one", used(0.5, 6.5), NOW)
    assert (look := pacer.outlook("one", NOW)) and look.runs_out_at is None
    pacer.saw("one", used(0.2, 5), NOW)
    assert (look := pacer.outlook("one", NOW)) and look.runs_out_at is None


def test_the_file(tmp_path: Path) -> None:
    file = tmp_path / "pacing" / "plans.json"
    Pacer(file).saw("one", used(0.6, 5), NOW)
    assert Pacer(file).advise(SMALL, ["one"], ["mac"], NOW).because == "saving"
    known = json.loads(file.read_text())["plans"]["one"]
    assert known.keys() == {"at", "limits", "no", "saves"} and all(limit.keys() == {"used", "ends", "span"} for limit in known["limits"].values())
    for text in ("", "{", "[]", "null", '{"one": {}}', '{"version": 0, "plans": {"one": 1}}'):
        file.write_text(text)
        assert Pacer(file).outlook("one", NOW) is None
    pacer = Pacer(file)
    pacer.saw("one", used(0.6, 5), NOW)
    pacer.forget()
    assert not file.exists() and pacer.outlook("one", NOW) is None


def test_months(capsys: pytest.CaptureFixture[str]) -> None:
    """In no life it is worse than the best habit, and in all of them together it is better."""
    advisers: dict[str, Callable[[], Any]] = {**HABITS, "pacer": Pacer}
    everything: dict[str, list[Any]] = {name: [] for name in advisers}
    for life in LIVES:
        months = [month(life, seed) for seed in range(900, 920)]
        scores = {name: [play(each, make()) for each in months] for name, make in advisers.items()}
        for name in advisers:
            everything[name] += scores[name]
        worth = {name: mean(score.value for score in scores[name]) for name in advisers}
        best = max(worth[name] for name in HABITS)
        with capsys.disabled():
            print(f"\n{life.name:14}" + "".join(f"{name:>8} {value:5.0f}" for name, value in worth.items()), end="")
        assert worth["pacer"] > 0.985 * best, life.name
    worth = {name: mean(score.value for score in scores) for name, scores in everything.items()}
    hard = {name: sum(score.hard_by_strong for score in scores) / sum(score.hard for score in scores) for name, scores in everything.items()}
    assert worth["pacer"] > 1.02 * max(worth[name] for name in HABITS)
    assert hard["pacer"] > max(hard[name] for name in HABITS)
    assert mean(score.flips for score in everything["pacer"]) < 6
