"""The Mac reports capabilities. No phone request can probe a folder or change access."""

import asyncio
import hashlib
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Protocol

from fastapi import Depends, FastAPI
from pydantic import BaseModel, StrictBool

from .localmodels import drives
from .platform import at
from .own_folders import personal
from .rights import allow

_NOT_READY = 21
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
    """Windows and Linux let every program of a person read their files. So there a folder only counts as closed when it
    really turns us away, and not when it is missing or a card reader has no card."""

    def targets(self) -> dict[str, Path]:
        result = {name.lower(): personal(name) for name in ("Desktop", "Documents", "Downloads")}
        for name, identity in drives.connected(exact=True).items():
            key = hashlib.sha256(os.fsencode(name) + b"\0" + identity).hexdigest()
            result[key] = Path(drives.folder_of(name))
        return result

    def readable(self, path: Path) -> bool:
        def look() -> None:
            fd = at.open(path, os.O_RDONLY | at.O_DIRECTORY | at.O_NOFOLLOW)
            try:
                with at.scandir(fd) as entries:
                    next(entries, None)
            finally:
                os.close(fd)

        try:
            drives.ask(path, look)
            return True
        except PermissionError as exc:
            return sys.platform != "darwin" and getattr(exc, "winerror", None) == _NOT_READY
        except OSError:
            return sys.platform != "darwin"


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
