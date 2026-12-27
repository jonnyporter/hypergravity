"""`hyg limits`: one row for each plan, and never a number that no longer counts."""
from __future__ import annotations

from typing import Any

import pytest

from hypergravity_server.hyg import commands, limits

NOW = 1_798_000_000.0


def agent(id: str, *usage: dict, **more) -> dict:
    return {"id": id, "name": id.title(), "state": "ready", "kind": "builtin", "usage": list(usage), **more}


def usage(name: str, used: float, resets: float | None = None) -> dict:
    return {"name": name, "used": used, "resets_at": resets}


def test_one_row_for_each_signed_in_plan() -> None:
    found = limits.rows(
        [
            agent("codex", usage("5 hours", 0.12), usage("Week", 0.03, NOW + 900)),
            agent("claude", state="signed_out"),
            agent("mine", kind="api"),
            agent("grok"),
            agent("antigravity"),
        ],
        [],
        NOW,
    )
    assert [row["id"] for row in found] == ["codex", "antigravity"]
    assert limits.column(found[0]["main"]) == "3%"
    assert limits.column(found[1]["main"]) == "No data"


def test_old_and_passed_numbers_are_said() -> None:
    workers = [{"id": "claude", "usage": [], "outlook": {"seen_at": NOW - 3600, "resets_at": NOW + 900, "runs_out_at": NOW + 300}}]
    old = limits.rows([agent("claude", usage("Week", 0.8, NOW + 900))], workers, NOW)[0]
    assert old["as_of"] == NOW - 3600 and old["lasts_until"] == NOW + 300
    passed = limits.rows([agent("claude", usage("Week", 0.8, NOW - 1))], workers, NOW)[0]
    assert limits.column(passed["main"]) == "Limit reset" and passed["as_of"] is None
    assert "Not checked since reset" in limits.notes(passed, NOW, False)


@pytest.mark.parametrize(("used", "shown"), [(0.93, "93%"), (0.8707, "88%"), (0.17, "17%"), (0.29, "29%"), (0, "0%"), (0.9999, "99%")])
def test_what_is_left_is_rounded_down_as_the_agents_do_it(used: float, shown: str) -> None:
    found = limits.rows([agent("claude", usage("Week", used))], [], NOW)
    assert limits.column(found[0]["main"]) == shown


def test_the_agent_says_from_when_its_numbers_are() -> None:
    workers = [{"id": "claude", "usage": [], "outlook": {"seen_at": NOW - 7200, "resets_at": None, "runs_out_at": None}}]
    fresh = limits.rows([agent("claude", usage("Week", 0.8), usage_at=NOW - 5)], workers, NOW)[0]
    assert fresh["as_of"] is None
    old = limits.rows([agent("claude", usage("Week", 0.8), usage_at=NOW - 3600)], workers, NOW)[0]
    assert old["as_of"] == NOW - 3600


async def test_it_waits_until_the_numbers_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    async def at_once(_: float) -> None: ...

    asked: list[str] = []

    class Mac:
        async def get(self, path: str) -> dict[str, Any]:
            asked.append(path)
            used = min(len(asked), 3) / 10
            return {"agents": [agent("claude", usage("Week", used), reads_usage=len(asked) < 3)]}

    monkeypatch.setattr(commands.asyncio, "sleep", at_once)
    found = await commands.all_agents(Mac(), with_limits=True)  # type: ignore[arg-type]
    assert found[0]["usage"][0]["used"] == 0.3 and asked == ["/api/agents?in_view=true"] * 3
    # Whoever only wants to know who is there waits for no numbers.
    asked.clear()
    await commands.all_agents(Mac())  # type: ignore[arg-type]
    assert asked == ["/api/agents"]


def test_the_table_fits_78_columns() -> None:
    found = limits.rows(
        [agent("claude", usage("Week", 1, NOW + 500_000), usage("seven day opus", 0.5, NOW + 500_000), label="a long account name " * 3)],
        [],
        NOW,
    )
    lines = limits.table(found, NOW, False)
    assert all(len(text) <= 78 for _, text in lines)
    assert lines[1][0] == "full" and "Used up" in lines[1][1]


def test_long_labels_still_identify_the_used_up_account() -> None:
    first, second = "a" * 40 + "1", "a" * 40 + "2"
    found = limits.rows(
        [
            agent("claude", usage("Week", 1, NOW + 3600), label=first),
            agent("second", usage("Week", 0.2), name="Claude", kind="account", parent_id="claude", label=second),
        ],
        [],
        NOW,
    )
    lines = limits.table(found, NOW, True)
    assert all(len(text) <= 78 for _, text in lines)
    assert first in "".join(text for kind, text in lines if kind == "full")
    assert second in "".join(text for kind, text in lines if kind == "row")
