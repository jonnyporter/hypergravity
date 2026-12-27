"""hyg follows automatic repairs and leaves a new conversation to its author."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from hypergravity_server.hyg.follow import Follower
from hypergravity_server.hyg.screen import Screen


class Events:
    def __init__(self, events: list[dict[str, Any]]) -> None:
        self.events = iter(map(json.dumps, events))

    def __aiter__(self) -> Events:
        return self

    async def __anext__(self) -> str:
        return await self.recv()

    async def recv(self) -> str:
        return next(self.events)


def work(state: str, number: int) -> dict[str, Any]:
    return dict(state=state, line="Checking", why="checking", main=None, clash=None,
                checks=dict(name="sh check.sh", state="failed", failed=1, fix_round=number, fix_rounds=2),
                next={"do": "fix_checks", "title": "Fix checks"})


class Helper:
    def __init__(self, rounds: int) -> None:
        self.remaining = rounds

    async def get(self, path: str) -> dict[str, Any]:
        if path.endswith("/changes"):
            return {}
        state = "working" if self.remaining else "needs_you"
        current = work(state, 2 - self.remaining)
        self.remaining -= 1
        return {"session": {"work": current, "last_run": {"outcome": "completed"}}}


@pytest.mark.parametrize("as_json", [True, False])
async def test_follow_two_automatic_repairs(as_json: bool) -> None:
    events: list[dict[str, Any]] = [{"type": "status", "state": "idle"}]
    for n in (1, 2):
        events.extend([
            {"type": "work_updated", "work": work("working", n)},
            {"type": "message_created", "message": {"role": "user", "content": f"Failed\nPlease repair {n}",
                "asked": {"do": "fix_checks", "auto": True, "round": n, "of_rounds": 2}}},
            {"type": "status", "state": "thinking"},
            {"type": "message_created", "message": {"role": "assistant", "id": str(n)}},
            {"type": "content_delta", "message_id": str(n), "delta": f"Fixing {n}"},
            {"type": "status", "state": "idle"},
        ])
    out, err = io.StringIO(), io.StringIO()
    follow = Follower(Helper(2), Screen(out, err), None, "id", as_json=as_json)  # type: ignore[arg-type]
    follow._has_begun = True
    assert await follow._listen(Events(events)) == 1  # type: ignore[arg-type]
    if as_json:
        rows = list(map(json.loads, out.getvalue().splitlines()))
        assert rows[:-2] == events
        assert rows[-2]["work"]["state"] == "needs_you"
        assert rows[-1]["type"] == "ended" and rows[-1]["exit_code"] == 1
    else:
        for n in (1, 2):
            assert f"round {n} of 2" in err.getvalue() and f"Please repair {n}" in err.getvalue()
            assert f"Fixing {n}" in out.getvalue()
        assert "sh check.sh failed" in err.getvalue() and err.getvalue().count("Done") == 1
        assert "Fix checks: hyg fix" in err.getvalue()


async def test_another_person_starts_the_next_turn() -> None:
    events = Events([
        {"type": "status", "state": "idle"},
        {"type": "message_created", "message": {"role": "user", "content": "Another request"}},
        {"type": "status", "state": "thinking"},
    ])
    err = io.StringIO()
    follow = Follower(Helper(1), Screen(io.StringIO(), err), None, "id")  # type: ignore[arg-type]
    follow._has_begun = True
    assert await follow._listen(events) == 0  # type: ignore[arg-type]
    assert "Another request" not in err.getvalue()
