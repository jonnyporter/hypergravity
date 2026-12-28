"""Run with pytest -q -s tests/time_borrow.py for the isolated helper fixtures."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import Any

import pytest

from hypergravity_server.lmstudio import StreamEvent
from hypergravity_server.places.answers import borrow
from tests.support.scripted_model import MODEL, ScriptedModel
from tests.test_borrow import choose, paired

WORDS = 128


class Words(ScriptedModel):
    async def stream_chat_completion(self, **args: Any) -> AsyncIterator[StreamEvent]:
        for _ in range(WORDS):
            await asyncio.sleep(0)
            yield StreamEvent(kind="content_delta", text="word ")
        yield StreamEvent(kind="done", finish_reason="stop")


@pytest.mark.parametrize("relay", [False, True])
async def test_times(tmp_path: Path, relay: bool) -> None:
    model = Words()
    async with paired(tmp_path, model, relay=relay) as (local, _, phone, peer):
        choice = await choose(phone, peer)
        await local.state.places.wait_refreshes()
        client, _ = local.state.places.model_client(choice["id"])
        args = {"model_id": MODEL, "messages": [{"role": "user", "content": "Go"}]}

        async def run(remote: bool) -> tuple[float, float]:
            times = []
            start = perf_counter_ns()
            stream = borrow(client, {"version": 1, **args}) if remote else model.stream_chat_completion(**args)
            async for event in stream:
                if event.kind == "content_delta":
                    times.append(perf_counter_ns())
            assert len(times) == WORDS
            return (times[0] - start) / 1000, (times[-1] - times[0]) / (WORDS - 1) / 1000

        pairs = []
        for i in range(12):
            times = {remote: await run(remote) for remote in (bool(i % 2), not i % 2)}
            if i:
                pairs.append((times[False], times[True]))
        print("\n", "relay" if relay else "TCP", "microseconds per round, direct / borrowed / paired difference")
        for j, name in enumerate(("first", "per word")):
            delta = [b[j] - a[j] for a, b in pairs]
            print(name, [round(median(sample), 2) for sample in (
                [a[j] for a, _ in pairs], [b[j] for _, b in pairs], delta
            )], "range of differences", round(min(delta), 2), round(max(delta), 2))
