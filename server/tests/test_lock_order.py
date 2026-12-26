"""A lock cycle should fail at the second acquisition."""

import asyncio

import pytest


async def test_recursive_lock() -> None:
    lock = asyncio.Lock()
    async with lock:
        with pytest.raises(AssertionError, match="Lock cycle"):
            await lock.acquire()


async def test_inverted_order() -> None:
    first, second = asyncio.Lock(), asyncio.Lock()
    ready = asyncio.Event()

    async def worker() -> None:
        async with second:
            ready.set()
            async with first:
                pass

    async with first:
        other = asyncio.create_task(worker())
        await ready.wait()
        with pytest.raises(AssertionError, match="Lock cycle"):
            await second.acquire()
    await other
