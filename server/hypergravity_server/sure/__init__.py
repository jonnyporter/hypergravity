"""After waiting for a lock, compare once more before changing anything."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import Request


async def recheck(request: Request) -> None:
    if hasattr(request.state, "receipt"):
        await request.app.state.sure.guard(request, again=True)
