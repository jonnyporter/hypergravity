"""The Mac reports capabilities. No phone request can probe a folder or change access."""

import asyncio
import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Protocol

from fastapi import Depends, FastAPI
from pydantic import BaseModel, StrictBool

from .localmodels import drives
from .rights import allow

Name = Literal["desktop", "documents", "downloads", "drives", "accessibility", "screen",
               "network", "login", "awake", "notifications", "microphone", "speech"]


class Report(BaseModel):
    states: dict[Name, StrictBool]


class Folder(BaseModel):
    key: str


class Folders(Protocol):
    def targets(self) -> dict[str, Path]: ...
    def readable(self, path: Path) -> bool: ...


class MacFolders:
    def targets(self) -> dict[str, Path]:
        result = {name.lower(): Path.home() / name for name in ("Desktop", "Documents", "Downloads")}
        for name, identity in drives.connected(exact=True).items():
            key = hashlib.sha256(os.fsencode(name) + b"\0" + identity).hexdigest()
            result[key] = Path("/Volumes") / name
        return result

    def readable(self, path: Path) -> bool:
        def look() -> None:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                with os.scandir(fd) as entries:
                    next(entries, None)
            finally:
                os.close(fd)

        try:
            drives.ask(path, look)
            return True
        except OSError:
            return False


def register_permissions(app: FastAPI, auth: Callable[..., Any], folders: Folders) -> None:
    local = [Depends(auth), allow("mac_only")]
    latest = Report(states={})
    lock = asyncio.Lock()

    @app.get("/api/permissions", dependencies=[Depends(auth), allow("all")])
    async def read() -> Report:
        return latest

    @app.post("/api/permissions", dependencies=local)
    async def update(body: Report) -> Report:
        nonlocal latest
        latest = body
        return latest

    @app.get("/api/permissions/folders", dependencies=local)
    async def targets() -> list[str]:
        return list(folders.targets())

    @app.post("/api/permissions/folders", dependencies=local)
    async def check(body: Folder) -> dict[str, bool]:
        # Resolve only known keys against the current mounts, even after a disconnect.
        async with lock:
            path = folders.targets().get(body.key)
            return {"given": path is not None and await asyncio.to_thread(folders.readable, path)}
