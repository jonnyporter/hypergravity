"""Several sessions want one model."""

from __future__ import annotations

import asyncio

import pytest

from hypergravity_server.localmodels.turns import Turns


class Office:
    def __init__(self) -> None:
        self.turns = Turns(lambda last, coming: 0.05 if last.model == coming.model else 0.3)
        self.order: list[str] = []

    async def step(self, who: str, *, more: bool, model: str = "one", takes: float = 0.01) -> None:
        async with self.turns.take(who, model) as turn:
            self.order.append(who)
            await asyncio.sleep(takes)
            turn.comes_back = more

    async def work(self, who: str, steps: int, tool: float = 0.0, model: str = "one") -> None:
        for number in range(steps):
            await self.step(who, more=number < steps - 1, model=model)
            await asyncio.sleep(tool)


async def test_one_at_a_time_in_the_order_they_came() -> None:
    office = Office()
    await asyncio.gather(*(office.step(who, more=False) for who in "abcd"))
    assert "".join(office.order) == "abcd"
    assert not office.turns.is_taken and not office.turns.others_wait


async def test_a_session_keeps_it_until_its_work_is_done() -> None:
    office = Office()
    await asyncio.gather(office.work("a", 4, 0.01), office.work("b", 3, 0.01))
    assert "".join(office.order) == "aaaabbb"


async def test_a_long_tool_lets_others_in() -> None:
    office = Office()
    await asyncio.gather(office.work("a", 2, 0.15), office.step("b", more=False))
    assert "".join(office.order) == "aba"


async def test_another_model_waits_longer() -> None:
    office = Office()
    await asyncio.gather(office.work("a", 3, 0.15), office.step("b", more=False, model="two"))
    assert "".join(office.order) == "aaab"


async def test_nobody_keeps_it_for_ever() -> None:
    office = Office()
    office.turns.longest = 0.05
    await asyncio.gather(office.work("a", 30), office.step("b", more=False))
    assert 1 < office.order.index("b") < 12 and office.order.count("a") == 30


async def test_who_goes_away_is_not_waited_for() -> None:
    office = Office()
    first = asyncio.create_task(office.step("a", more=False, takes=0.1))
    await asyncio.sleep(0.01)
    assert office.turns.must_wait("b", "one")
    second = asyncio.create_task(office.step("b", more=False))
    third = asyncio.create_task(office.step("c", more=False))
    await asyncio.sleep(0.01)
    second.cancel()
    await asyncio.gather(first, third)
    with pytest.raises(asyncio.CancelledError):
        await second
    assert office.order == ["a", "c"]
    assert not office.turns.must_wait("d", "one")


async def test_a_crash_gives_the_turn_back() -> None:
    office = Office()
    with pytest.raises(ZeroDivisionError):
        async with office.turns.take("a", "one"):
            raise ZeroDivisionError
    assert not office.turns.is_taken
    await asyncio.wait_for(office.step("b", more=False), 1)


async def test_patience_ends_at_the_five_minute_limit() -> None:
    turns = Turns(lambda *_: 45)
    async with turns.take("a", "one") as turn:
        turn.comes_back = True
        turns._since -= 299.98
    async with asyncio.timeout(1):
        async with turns.take("b", "two"):
            assert turns.is_taken


async def test_a_cancelled_waiter_leaves_no_timer() -> None:
    office = Office()
    await office.step("a", more=True)
    waiting = asyncio.create_task(office.step("b", more=False, model="two"))
    await asyncio.sleep(0)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert office.turns._timer is None
