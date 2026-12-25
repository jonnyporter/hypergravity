"""The routes for files. What they promise stands in `docs/plan/files-contract.md`."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import words
from ..clients import RELAY_HOST, is_this_mac
from .finding import Finder
from .pages import Files, Place
from .spots import Refused

FILES_SOCKET = "/ws/files"

_Path = Annotated[str, Field(min_length=1, max_length=4096)]
# Twice what a file can have, so that one that is too large hears so in words.
_Text = Annotated[str, Field(max_length=4 * 1024 * 1024)]


class SaveRequest(BaseModel):
    path: _Path
    text: _Text
    based_on: str | None = None
    base: _Text | None = None


class NewRequest(BaseModel):
    path: _Path
    text: _Text = ""
    is_folder: bool = False


class RenameRequest(BaseModel):
    path: _Path
    to: _Path


class PathRequest(BaseModel):
    path: _Path


class UndoRequest(BaseModel):
    undo: str = Field(max_length=100)


def may_see_keys(host: str | None) -> bool:
    """On this Mac, or through the relay, where nobody in between can read it. In a network at home others can."""
    return is_this_mac(host) or host == RELAY_HOST


async def place_for(state: Any, host: str | None, session: str | None, project: str | None) -> Place:
    if (session is None) == (project is None):
        raise Refused(422, "Name a session or a project, one of the two.")
    if session is not None:
        found = await state.db.get_session(session)
        if found is None:
            raise Refused(404, "Session not found")
        return Place(found.workspace_path, found)
    assert project is not None
    known = {state.work.project_of(found) for found in await state.db.list_sessions()}
    if os.path.realpath(project) in known:
        return Place(project)
    if not is_this_mac(host):
        raise Refused(403, words.NO_KNOWN_PROJECT)
    return Place(project, is_alone=True)


async def _place(request: Request, session: str | None = None, project: str | None = None) -> Place:
    return await place_for(request.app.state, request.client.host if request.client else None, session, project)


async def _own_place(place: Annotated[Place, Depends(_place)]) -> Place:
    """For everything that is more than one file which somebody has opened."""
    if place.is_alone:
        raise Refused(403, words.NO_KNOWN_PROJECT)
    return place


AnyPlace = Annotated[Place, Depends(_place)]
OwnPlace = Annotated[Place, Depends(_own_place)]


async def hear(state: Any, page: str, host: str | None, payload: Any) -> None:
    """What a page says over its socket: everything that it shows now."""
    wanted: list[tuple[Place, str, str | None]] = []
    for one in payload.get("watch", []) if isinstance(payload, dict) else []:
        path, version = one.get("path"), one.get("version")
        if not isinstance(path, str) or not isinstance(version, str | None):
            continue
        try:
            wanted.append((await place_for(state, host, one.get("session"), one.get("project")), path, version))
        except Refused:
            continue
    await state.files.watch(page, wanted)


def register_file_routes(
    app: FastAPI, require_auth: Callable[..., Any], may_listen: Callable[[WebSocket], bool]
) -> None:
    guards = [Depends(require_auth)]

    @app.exception_handler(Refused)
    async def say_why(request: Request, exc: Refused) -> JSONResponse:
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    def files(request: Request) -> Files:
        found: Files = request.app.state.files
        return found

    def finder(request: Request) -> Finder:
        found: Finder = request.app.state.finder
        return found

    def is_safe(request: Request) -> bool:
        return may_see_keys(request.client.host if request.client else None)

    @app.get("/api/files/open", dependencies=guards)
    async def open_file(place: AnyPlace, path: str, request: Request, as_text: bool = False) -> dict[str, Any]:
        return await files(request).open(place, path, as_text=as_text, may_see=is_safe(request))

    @app.put("/api/files/save", dependencies=guards)
    async def save_file(place: AnyPlace, body: SaveRequest, request: Request) -> dict[str, Any]:
        return await files(request).save(
            place, body.path, body.text, body.based_on, body.base, may_see=is_safe(request)
        )

    @app.post("/api/files/new", dependencies=guards)
    async def new_file(place: OwnPlace, body: NewRequest, request: Request) -> dict[str, Any]:
        made = await files(request).new(place, body.path, body.text, is_folder=body.is_folder)
        finder(request).look_again()
        return made

    @app.post("/api/files/rename", dependencies=guards)
    async def rename_file(place: OwnPlace, body: RenameRequest, request: Request) -> dict[str, Any]:
        moved = await files(request).rename(place, body.path, body.to)
        finder(request).look_again()
        return moved

    @app.post("/api/files/delete", dependencies=guards)
    async def delete_file(place: OwnPlace, body: PathRequest, request: Request) -> dict[str, Any]:
        gone = await files(request).delete(place, body.path)
        finder(request).look_again()
        return gone

    @app.post("/api/files/undo", dependencies=guards)
    async def undo_delete(body: UndoRequest, request: Request) -> dict[str, Any]:
        back = await files(request).undo(body.undo)
        finder(request).look_again()
        return back

    @app.get("/api/files/dropped", dependencies=guards)
    async def dropped_lines(place: OwnPlace, request: Request) -> dict[str, Any]:
        return await files(request).dropped(place)

    @app.post("/api/files/dropped/{id}/back", dependencies=guards)
    async def bring_lines_back(place: OwnPlace, id: str, request: Request) -> dict[str, Any]:
        return await files(request).bring_back(place, id)

    @app.delete("/api/files/dropped/{id}", dependencies=guards)
    async def let_lines_go(place: OwnPlace, id: str, request: Request) -> dict[str, Any]:
        await files(request).let_go(place, id)
        return {}

    @app.get("/api/files/names", dependencies=guards)
    async def find_names(
        place: OwnPlace, request: Request, query: Annotated[str, Query(max_length=200)] = "",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict[str, Any]:  # fmt: skip
        return await finder(request).names(place, query, limit)

    @app.get("/api/files/words", dependencies=guards)
    async def find_words(
        place: OwnPlace, request: Request, query: Annotated[str, Query(max_length=1000)], case: bool = False,
        regex: bool = False, whole: bool = False, limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    ) -> dict[str, Any]:  # fmt: skip
        return await finder(request).words(place, query, is_case=case, is_regex=regex, is_whole=whole, limit=limit)

    @app.get("/api/files/folder", dependencies=guards)
    async def list_folder(place: OwnPlace, request: Request, path: str = "") -> dict[str, Any]:
        return await finder(request).folder(place, path)

    @app.websocket(FILES_SOCKET)
    async def files_socket(websocket: WebSocket) -> None:
        if not may_listen(websocket):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        state, host = websocket.app.state, websocket.client.host if websocket.client else None
        page = state.files.connect(websocket)
        state.live_sockets.add(websocket)
        try:
            while True:
                payload = await websocket.receive_json()
                state.clients.note(host)
                await hear(state, page, host, payload)
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass
        finally:
            state.files.disconnect(page, websocket)
            state.live_sockets.discard(websocket)
