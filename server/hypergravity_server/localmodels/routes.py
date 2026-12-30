"""The routes about models on this Mac. docs/plan/models.md describes them for the clients."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..lmstudio import LMStudioClient
from ..models import ContextLength, LoadModelRequest
from ..platform import desktop
from ..rights import allow
from . import drives, words
from .downloads import NoRoom
from .find import DRIVE_MISSING, DRIVE_SILENT, NO_ACCESS, Place, drive_of
from .getting import Asks
from .hub import HubError
from .service import LocalModels

Guard = Callable[..., Awaitable[None]]


class ModelSettings(BaseModel):
    default_context_length: ContextLength | None = None
    # 0 is never.
    idle_minutes: int | None = Field(default=None, ge=0, le=24 * 60)
    # Empty for the folder that Hypergravity chooses.
    folder: str | None = None
    keep_read_gb: int | None = Field(default=None, ge=0, le=500)
    run_with: Literal["own", "lmstudio"] | None = None
    use_helper_models: bool | None = None


class PlaceRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class ModelRequest(BaseModel):
    model_id: str = Field(min_length=1, max_length=4096)
    confirmed: bool = False


class DownloadRequest(BaseModel):
    repo: str = Field(pattern=r"^[A-Za-z0-9_][\w.-]{0,95}/[A-Za-z0-9_][\w.-]{0,95}$")
    # Nothing takes the one that suits this Mac best.
    variant: str | None = Field(default=None, max_length=400)


class DownloadChange(BaseModel):
    do: Literal["pause", "resume", "cancel"]


def register_model_routes(app: FastAPI, require_auth: Guard, require_this_mac: Guard) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    all_guards = [Depends(require_auth), allow("all")]
    only_here = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    def client(request: Request) -> LMStudioClient:
        found: LMStudioClient = request.app.state.lmstudio
        return found

    def ours(request: Request) -> LocalModels:
        found = client(request)
        if not isinstance(found, LocalModels):
            raise HTTPException(status_code=409, detail=words.ENGINE_MISSING)
        return found

    @app.get("/api/models", dependencies=look_guards)
    async def get_models(request: Request, again: bool = False) -> dict[str, Any]:
        lm = client(request)
        if not isinstance(lm, LocalModels):
            return {"models": [m.model_dump() for m in await lm.list_models()]}
        if again:
            lm.look_in_the_background()
        models = await lm.list_models()
        folders = [Path(m.folder) for m in models if m.folder]
        return {
            "models": [m.model_dump() for m in models],
            "places": [
                {**_row(place), "models": sum(f.is_relative_to(place.folder) for f in folders)}
                for place in lm.library.places()
            ],
            "engines": lm.engines.about(),
            "looking": lm.is_looking,
        }

    @app.post("/api/models/load", dependencies=all_guards)
    async def load_model(body: LoadModelRequest, request: Request) -> dict[str, Any]:
        lm = client(request)
        try:
            await lm.load_model_streaming(body.model_id, context_length=body.context_length)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        request.app.state.model_memory.forget()
        return {
            "status": "loaded",
            "model_id": body.model_id,
            "context_length": lm.context_in_use(body.context_length),
        }

    @app.post("/api/models/unload", dependencies=all_guards)
    async def unload_models(request: Request) -> dict[str, str]:
        try:
            await client(request).unload_all()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        request.app.state.model_memory.forget()
        return {"status": "unloaded"}

    @app.get("/api/models/settings", dependencies=look_guards)
    async def get_model_settings(request: Request) -> dict[str, Any]:
        return await _settings(ours(request))

    @app.patch("/api/models/settings", dependencies=only_here)
    async def change_model_settings(body: ModelSettings, request: Request) -> dict[str, Any]:
        lm = ours(request)
        changes = body.model_dump(exclude_none=True)
        if folder := changes.get("folder"):
            changes["folder"] = str(await _folder(folder))
        await lm.change_settings(changes)
        return await _settings(lm)

    @app.post("/api/models/places", dependencies=only_here)
    async def add_place(body: PlaceRequest, request: Request) -> dict[str, bool]:
        lm = ours(request)
        lm.library.add_place(await _folder(body.path))
        lm.look_in_the_background()
        return {"looking": True}

    @app.delete("/api/models/places", dependencies=only_here)
    async def forget_place(body: PlaceRequest, request: Request) -> dict[str, bool]:
        lm = ours(request)
        if not lm.library.forget_place(body.path):
            raise HTTPException(status_code=404, detail=words.PLACE_UNKNOWN)
        lm.look_in_the_background()
        return {"looking": True}

    # --- Getting models and getting rid of them ---

    @app.get("/api/models/suggested", dependencies=look_guards)
    async def suggested_models(request: Request) -> dict[str, Any]:
        return await ours(request).getting.suggested()

    @app.get("/api/models/search", dependencies=look_guards)
    async def search_models(request: Request, q: str = "") -> dict[str, Any]:
        getting = ours(request).getting
        return await getting.search(q) if q.strip() else await getting.suggested()

    @app.get("/api/models/downloads", dependencies=look_guards)
    async def get_downloads(request: Request) -> dict[str, Any]:
        return {"downloads": ours(request).getting.downloads.rows()}

    @app.post("/api/models/downloads", dependencies=all_guards)
    async def start_download(body: DownloadRequest, request: Request) -> dict[str, Any]:
        with _trouble_told():
            return (await ours(request).getting.get(body.repo, body.variant)).row()

    @app.post("/api/models/helper", dependencies=all_guards)
    async def get_helper_model(body: ModelRequest, request: Request) -> dict[str, Any]:
        lm = ours(request)
        entry = lm.library.get(body.model_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=words.not_found(body.model_id))
        with _trouble_told():
            download = await lm.getting.get_helper(entry)
        if not lm.use_helper_models:
            await lm.change_settings({"use_helper_models": True})
        return download.row()

    @app.post("/api/models/downloads/{id}", dependencies=all_guards)
    async def change_download(id: str, body: DownloadChange, request: Request) -> dict[str, Any]:
        downloads = ours(request).getting.downloads
        download = downloads.get(id)
        if download is None:
            raise HTTPException(status_code=404, detail=words.DOWNLOAD_UNKNOWN)
        try:
            await {"pause": downloads.pause, "resume": downloads.resume, "cancel": downloads.cancel}[body.do](download)
        except NoRoom as exc:
            raise HTTPException(status_code=507, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=409, detail=_failed(exc, words.WHY_DRIVE)) from exc
        return download.row()

    @app.post("/api/models/trash", dependencies=all_guards)
    async def move_model_to_trash(body: ModelRequest, request: Request) -> Any:
        try:
            await ours(request).trash(body.model_id, confirmed=body.confirmed)
        except Asks as exc:
            question = str(exc)
            content = {"detail": question, "question": question, "apps": exc.apps}
            return JSONResponse(status_code=409, content=content)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"status": "in_trash"}

    @app.post("/api/models/reveal", dependencies=only_here)
    async def show_in_finder(body: ModelRequest, request: Request) -> dict[str, str]:
        entry = ours(request).library.get(body.model_id)
        if entry is None or not await asyncio.to_thread(drives.is_there, entry.found.path):
            raise HTTPException(status_code=404, detail=words.not_found(body.model_id))
        await asyncio.to_thread(desktop.show_in_folder, entry.found.path)
        return {"status": "shown"}


@contextmanager
def _trouble_told() -> Iterator[None]:
    """Turns what stops a download from beginning into an answer."""
    try:
        yield
    except NoRoom as exc:
        raise HTTPException(status_code=507, detail=str(exc)) from exc
    except HubError as exc:
        raise HTTPException(status_code=503 if exc.is_offline else 409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=409, detail=_failed(exc, words.WHY_NOT_WRITABLE)) from exc


def _failed(exc: OSError, why: str) -> str:
    is_silent = isinstance(exc, drives.DriveSilent)
    return words.download_failed(words.WHY_DRIVE_SILENT if is_silent else why)


async def _settings(lm: LocalModels) -> dict[str, Any]:
    """With the folder that is used when none is chosen."""
    folder = await asyncio.to_thread(lm.library.folder_for_new)
    return {**lm.library.settings, "folder_for_new": str(folder)}


async def _folder(path: str) -> Path:
    folder = Path(path).expanduser()
    try:
        is_one = folder.is_absolute() and await asyncio.to_thread(drives.ask, folder, folder.is_dir)
    except drives.DriveSilent as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not is_one:
        raise HTTPException(status_code=400, detail=words.PLACE_NOT_A_FOLDER)
    return folder


def _row(place: Place) -> dict[str, Any]:
    line = {
        NO_ACCESS: words.PLACE_NO_ACCESS,
        DRIVE_MISSING: words.place_drive_missing(drive_of(place.folder)),
        DRIVE_SILENT: words.drive_silent(drives.name_of(place.folder)),
    }.get(place.state)
    # For the screens both are the same: not to be had now, for the reason in the line.
    state = DRIVE_MISSING if place.state == DRIVE_SILENT else place.state
    return {
        "path": str(place.folder), "name": place.name, "kind": place.kind, "state": state,
        "line": line, "left_out": place.left_out,
    }
