"""After waiting for a lock, compare once more before changing anything."""

from fastapi import Request


async def recheck(request: Request) -> None:
    if hasattr(request.state, "receipt"):
        await request.app.state.sure.guard(request, again=True)
