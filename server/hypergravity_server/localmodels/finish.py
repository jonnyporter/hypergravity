"""Work that has to come to its end, also when the one who asked for it is gone."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from contextlib import suppress


async def finish[T](work: Awaitable[T]) -> T:
    """Keep the lock until cleanup ends, even if the caller cancels twice."""
    task = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            with suppress(asyncio.CancelledError):
                await asyncio.shield(task)
        raise
