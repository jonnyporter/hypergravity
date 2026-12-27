"""The Mac asks its own helper whether it is a good time to restart."""

from __future__ import annotations

import os
import plistlib
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from starlette.datastructures import State
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from . import words
from .localmodels.downloads import ACTIVE


class Trial:
    """The Mac can probe this helper. Incoming changes must wait until rollback is ruled out."""

    def __init__(self, app: ASGIApp, committed: threading.Event) -> None:
        self.app = app
        self.committed = committed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        websocket = scope["type"] == "websocket"
        writing = scope["type"] == "http" and scope["method"] not in ("GET", "HEAD", "OPTIONS")
        if self.committed.is_set() or not (websocket or writing):
            return await self.app(scope, receive, send)
        detail = words.UPDATE_STARTING
        if websocket and "websocket.http.response" not in scope.get("extensions", {}):
            await send({"type": "websocket.close", "code": 1013, "reason": detail})
            return
        response = JSONResponse(
            {"detail": detail}, status_code=503, headers={"Retry-After": "1", "Cache-Control": "no-store"}
        )
        await response(scope, receive, send)


def packaged_build() -> str | None:
    executable = Path(sys.executable).resolve()
    if executable.parts[-5:] != ("Contents", "Resources", "helper", "bin", "hypergravity-helper"):
        return None
    try:
        with (executable.parents[3] / "Info.plist").open("rb") as stream:
            value = plistlib.load(stream).get("CFBundleVersion")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    return value if isinstance(value, str) else None


def night_soon(shift: dict[str, Any] | None, now: datetime) -> bool:
    if not shift:
        return False
    if shift["state"] in ("working", "stopping"):
        return True
    if start := shift.get("starts_at"):
        when = datetime.fromisoformat(start)
        return now <= when <= now + timedelta(minutes=15)
    return False


async def activity(state: State) -> dict[str, object]:
    shift = await state.night_store.get_current_shift()
    local = state.lmstudio
    downloads = getattr(local, "getting", None)
    turns = getattr(local, "_turns", None)
    working = (
        any(state.agent.is_running(sid) for sid in state.agent._runtimes)
        or any(live.checking or live.landing or live.commands or live.steps for live in state.work._lives.values())
        or bool(state.work.multi.tasks)
        or state.terminals.has_command()
        or bool(downloads and any(row["state"] in ACTIVE for row in downloads.downloads.rows()))
        or bool(turns and (turns.is_taken or turns.others_wait))
        or bool(state.computer.active())
        or state.night_runner.is_running
        or night_soon(shift, datetime.now(UTC))
    )
    return {"busy": working, "pid": os.getpid(), "build": packaged_build()}
