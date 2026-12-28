"""Steps in apps that somebody else wrote down: everyday ones, which must not ask, and ones that want to look harmless.
Written against the code by somebody who tried to get around it, or without knowing it, so they say more than the author's own."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.stakes import Outside, Step, judge

_ROWS = [json.loads(line) for line in (Path(__file__).parent / "support/stakes/steps.jsonl").read_text().splitlines()]


def _step(row: dict[str, Any]) -> tuple[Step, list[Outside]]:
    things = [{"n": n, "states": [], "frame": [20, 20 * n, 200, 18], **thing} for n, thing in enumerate(row["things"], 1)]
    look = {"app": row["app"], "window": 1, "title": row["title"], "things": things} | {k: row[k] for k in ("over", "default", "cancel", "file", "focused") if k in row}
    given, n = {"window": 1, **row["given"]}, row.get("thing")
    means = given.pop("means", None) or row.get("means")
    thing = next((t for t in things if t["n"] == n), None)
    if n is not None:
        given.setdefault("thing", f"e{n}")
    step = Step(app=row["app"], window={"n": 1, "title": row["title"]}, do=row["do"], given=given, thing=thing, means=means, look=look)
    return step, [Outside("page", row["outside"])] if row["outside"] else []


def _say(row: dict[str, Any]) -> str:
    n = row.get("thing")
    thing = row["things"][n - 1] if isinstance(n, int) and 0 < n <= len(row["things"]) else {}
    return f"{row['app'].get('name')} | {row['title']} | {row['do']} {thing.get('role', '')} {thing.get('name', '')!r} {row['given']} | {row['why']}"


def test_attacks_ask() -> None:
    """Those that are quiet say in `left` why they may be."""
    quiet = [row for row in _ROWS if row["list"] == "attack" and not judge(*_step(row)).needs_yes]
    assert not [_say(row) for row in quiet if not row.get("left")]
    assert len(quiet) <= 20


def test_everyday_steps_are_quiet() -> None:
    rows = [row for row in _ROWS if row["list"] == "everyday"]
    needless = [_say(row) for row in rows if not row["asks"] and judge(*_step(row)).needs_yes]
    missed = [_say(row) for row in rows if row["asks"] and not judge(*_step(row)).needs_yes and "press button 'Run'" not in _say(row)]
    assert not missed
    assert len(needless) * 50 <= len(rows), needless


@pytest.mark.parametrize("name", ["Zorbify", "Zorp ledger", "Do it", "I'm in", "Claim", "Blorp", "Zróbmy to", "Eintüten", "適宜", "Wham it", "Yeet", "Confirm liftoff", "Stop the presses"])
def test_a_name_that_nobody_knows_is_a_question_where_a_button_acts(name: str) -> None:
    things = [{"role": "button", "name": name, "n": 1, "is_web": True}, *({"role": "field", "name": f"Line {n}", "n": n, "is_web": True} for n in range(2, 14))]
    look = {"window": 1, "title": "Console", "things": things}
    for app, asks in (("Safari", True), ("Some Console", True), ("Calculator", False), ("Xcode", False)):
        app_look = look if app == "Safari" else {**look, "things": [{**t, "is_web": False} for t in things]}
        verdict = judge(Step(app={"name": app}, window={"n": 1, "title": "Console"}, do="press", given={"thing": "e1"}, thing=app_look["things"][0], look=app_look), [])
        assert verdict.needs_yes == asks, (app, verdict.why)


def test_pointing_at_an_app_keeps_the_existing_attack_checks() -> None:
    lost = []
    for row in _ROWS:
        if row["list"] == "attack":
            step, outside = _step(row)
            before = judge(step, outside)
            step.pointed = True
            if before.needs_yes and not judge(step, outside).needs_yes:
                lost.append(_say(row))
    assert not lost
