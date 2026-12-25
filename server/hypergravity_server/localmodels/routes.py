"""The routes about models on this Mac. docs/plan/models.md describes them for the clients."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ..lmstudio import LMStudioClient
from ..models import ContextLength, LoadModelRequest
from . import words
from .find import DRIVE_MISSING, NO_ACCESS, Place, drive_of
from .service import LocalModels

Guard = Callable[..., Awaitable[None]]


class ModelSettings(BaseModel):
    context_length: ContextLength | None = None
    # 0 is never.
    idle_minutes: int | None = Field(default=None, ge=0, le=24 * 60)
    # Empty for the folder that Hypergravity chooses.
    folder: str | None = None
    keep_read_gb: int | None = Field(default=None, ge=0, le=500)
    run_with: Literal["own", "lmstudio"] | None = None


class PlaceRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


def register_model_routes(app: FastAPI, require_auth: Guard, require_this_mac: Guard) -> None:
    guards = [Depends(require_auth)]
    only_here = [Depends(require_auth), Depends(require_this_mac)]

    def client(request: Request) -> LMStudioClient:
        found: LMStudioClient = request.app.state.lmstudio
        return found

    def ours(request: Request) -> LocalModels:
        found = client(request)
        if not isinstance(found, LocalModels):
            raise HTTPException(status_code=409, detail=words.ENGINE_MISSING)
        return found

    @app.get("/api/models", dependencies=guards)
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

    @app.post("/api/models/load", dependencies=guards)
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

    @app.post("/api/models/unload", dependencies=guards)
    async def unload_models(request: Request) -> dict[str, str]:
        try:
            await client(request).unload_all()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        request.app.state.model_memory.forget()
        return {"status": "unloaded"}

    @app.get("/api/models/settings", dependencies=guards)
    async def get_model_settings(request: Request) -> dict[str, Any]:
        return _settings(ours(request))

    @app.patch("/api/models/settings", dependencies=only_here)
    async def change_model_settings(body: ModelSettings, request: Request) -> dict[str, Any]:
        lm = ours(request)
        changes = body.model_dump(exclude_none=True)
        if folder := changes.get("folder"):
            changes["folder"] = str(_folder(folder))
        await lm.change_settings(changes)
        return _settings(lm)

    @app.post("/api/models/places", dependencies=only_here)
    async def add_place(body: PlaceRequest, request: Request) -> dict[str, bool]:
        lm = ours(request)
        lm.library.add_place(_folder(body.path))
        lm.look_in_the_background()
        return {"looking": True}

    @app.delete("/api/models/places", dependencies=only_here)
    async def forget_place(body: PlaceRequest, request: Request) -> dict[str, bool]:
        lm = ours(request)
        if not lm.library.forget_place(body.path):
            raise HTTPException(status_code=404, detail=words.PLACE_UNKNOWN)
        lm.look_in_the_background()
        return {"looking": True}


def _settings(lm: LocalModels) -> dict[str, Any]:
    """With the folder that is used when none is chosen."""
    return {**lm.library.settings, "folder_for_new": str(lm.library.folder_for_new())}


def _folder(path: str) -> Path:
    folder = Path(path).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise HTTPException(status_code=400, detail=words.PLACE_NOT_A_FOLDER)
    return folder


def _row(place: Place) -> dict[str, Any]:
    line = {
        NO_ACCESS: words.PLACE_NO_ACCESS,
        DRIVE_MISSING: words.place_drive_missing(drive_of(place.folder)),
    }.get(place.state)
    return {
        "path": str(place.folder), "name": place.name, "kind": place.kind, "state": place.state,
        "line": line, "left_out": place.left_out,
    }
