"""The routes for files. What they promise stands in `docs/plan/files-contract.md`."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.requests import HTTPConnection
from fastapi.responses import JSONResponse
from starlette.websockets import WebSocketDisconnected
from pydantic import BaseModel, Field, model_validator

from .. import words
from ..clients import is_this_mac
from ..rights import allow, caller_rights, require_rights
from ..sure import recheck
from .asked import Asked
from .finding import Finder
from .given import MOST_AT_ONCE, Given
from .keys import Keys
from .losses import Losses
from .pages import MOST_WATCHED, Files, Place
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


class GivenRequest(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=1000)]
    size: Annotated[int, Field(ge=0)]


class UndoRequest(BaseModel):
    undo: str = Field(max_length=100)


_Name = Annotated[str, Field(min_length=1, max_length=200)]
_Names = Annotated[list[_Name], Field(max_length=1000)]
_Value = Annotated[str, Field(max_length=64 * 1024)]


class ShowKeyRequest(BaseModel):
    path: _Path
    name: _Name


class SaveKeysRequest(BaseModel):
    path: _Path
    set: Annotated[dict[_Name, _Value], Field(max_length=1000)] = {}
    remove: _Names = []
    # From where: "project", or the id of a session that has its own copy.
    take: Annotated[dict[_Name, _Name], Field(max_length=1000)] = {}
    everywhere: _Names = []
    only_new: bool = False


class PasteKeysRequest(BaseModel):
    path: _Path
    text: Annotated[str, Field(max_length=256 * 1024)]
    replaces: _Names = []


class MakeKeysRequest(BaseModel):
    path: _Path | None = None


class PutBackKeysRequest(BaseModel):
    names: _Names | None = None


class AnswerSecretRequest(BaseModel):
    value: Annotated[str, Field(max_length=64 * 1024)] | None = Field(default=None, repr=False)
    refused: bool = False

    @model_validator(mode="after")
    def _one_of_two(self) -> AnswerSecretRequest:
        if (self.value is not None) == self.refused:
            raise ValueError("Give a value or refuse, one of the two.")
        return self


def may_see_keys(connection: HTTPConnection) -> bool:
    """Only callers with 'all' or 'mac_only' rights may read or write secret values."""
    return caller_rights(connection) in ("all", "mac_only")


def _session_move_lock(state: Any, session_id: str) -> str | None:
    checker = getattr(state.work, "move_lock_reason", None)
    return checker(session_id) if callable(checker) else None


def _paths_overlap(a: str, b: str) -> bool:
    if a == b:
        return True
    pa, pb = Path(a), Path(b)
    return pa.is_relative_to(pb) or pb.is_relative_to(pa)


async def _affected_session_ids(
    state: Any,
    place: Place,
    *,
    env_spread: bool = False,
    everywhere: Sequence[str] = (),
) -> list[str]:
    sessions = await state.db.list_sessions()
    ids: set[str] = set()
    if place.session is not None:
        ids.add(place.session.id)
        if env_spread:
            is_copy = bool(place.session.is_in_copy and place.session.copy_of)
            if not is_copy or everywhere:
                project_root = os.path.realpath(
                    place.session.copy_of
                    if is_copy and place.session.copy_of
                    else place.folder
                )
                for session in sessions:
                    if session.id == place.session.id:
                        continue
                    if session.is_in_copy and session.copy_of:
                        if _paths_overlap(os.path.realpath(session.copy_of), project_root):
                            ids.add(session.id)
                    elif is_copy and _paths_overlap(
                        os.path.realpath(session.workspace_path), project_root
                    ):
                        ids.add(session.id)
    else:
        target = os.path.realpath(place.folder)
        for session in sessions:
            if _paths_overlap(os.path.realpath(session.workspace_path), target):
                ids.add(session.id)
            elif (
                env_spread
                and session.is_in_copy
                and session.copy_of
                and _paths_overlap(os.path.realpath(session.copy_of), target)
            ):
                ids.add(session.id)
    return sorted(ids)


@asynccontextmanager
async def _session_locks(state: Any, session_ids: Sequence[str]) -> AsyncIterator[None]:
    steps = getattr(state, "steps", None)
    lock_for = getattr(steps, "lock_for", None)
    if not callable(lock_for):
        yield
        return
    # Acquire in sorted order so concurrent overlapping writes never deadlock.
    async with AsyncExitStack() as stack:
        for sid in sorted(set(session_ids)):
            await stack.enter_async_context(lock_for(sid))
        yield


async def _ensure_env_spread_writable(
    state: Any,
    place: Place,
    *,
    everywhere: Sequence[str] = (),
) -> None:
    moves = getattr(state, "moves", None)
    checker = getattr(moves, "lock_reason_for_env_spread", None)
    if callable(checker):
        sessions = await state.db.list_sessions()
        if reason := checker(place.folder, place.session, sessions, everywhere=everywhere):
            raise Refused(409, reason)


async def _ensure_place_writable(state: Any, place: Place) -> None:
    if place.session is not None:
        if reason := _session_move_lock(state, place.session.id):
            raise Refused(409, reason)
        return
    moves = getattr(state, "moves", None)
    folder_checker = getattr(moves, "lock_reason_for_folder", None)
    if callable(folder_checker):
        sessions = await state.db.list_sessions()
        if reason := folder_checker(place.folder, sessions):
            raise Refused(409, reason)


async def place_for(connection: HTTPConnection, session: str | None, project: str | None) -> Place:
    state = connection.app.state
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
    if "phone" in connection.scope or not is_this_mac(connection.client.host if connection.client else None):
        raise Refused(403, words.NO_KNOWN_PROJECT)
    return Place(project, is_alone=True)


async def _place(request: Request, session: str | None = None, project: str | None = None) -> Place:
    return await place_for(request, session, project)


async def _own_place(place: Annotated[Place, Depends(_place)]) -> Place:
    """For everything that is more than one file which somebody has opened."""
    if place.is_alone:
        raise Refused(403, words.NO_KNOWN_PROJECT)
    return place


AnyPlace = Annotated[Place, Depends(_place)]
OwnPlace = Annotated[Place, Depends(_own_place)]


_LONGEST_FOR_WATCHES = 1.0


def _hearing(state: Any) -> set[asyncio.Event]:
    active: set[asyncio.Event] | None = getattr(state, "_hearing", None)
    if active is None:
        active = set()
        state._hearing = active
    return active


async def _wait_for_watches(state: Any) -> None:
    """Lets any watch update already received on `/ws/files` finish before a write runs."""
    for _ in range(8):
        await asyncio.sleep(0)
        pending = list(_hearing(state))
        if not pending:
            return
        try:
            async with asyncio.timeout(_LONGEST_FOR_WATCHES):
                await asyncio.gather(*(done.wait() for done in pending))
        except TimeoutError:
            # A slow folder of another file is no reason to hold back what somebody has written.
            return


async def hear(websocket: WebSocket, page: str, payload: Any) -> None:
    """What a page says over its socket: everything that it shows now."""
    watch = payload.get("watch") if isinstance(payload, dict) else None
    if not isinstance(watch, list):
        return
    state = websocket.app.state
    done = asyncio.Event()
    active = _hearing(state)
    active.add(done)
    try:
        wanted: list[tuple[Place, str, str | None]] = []
        for one in watch[:MOST_WATCHED]:
            if not isinstance(one, dict):
                continue
            path, version = one.get("path"), one.get("version")
            session, project = one.get("session"), one.get("project")
            if not isinstance(path, str) or not isinstance(version, str | None):
                continue
            if not all(name is None or isinstance(name, str) and "\0" not in name for name in (session, project)):
                continue
            try:
                wanted.append((await place_for(websocket, session, project), path, version))
            except Refused:
                continue
        await state.files.watch(page, wanted)
    finally:
        active.discard(done)
        done.set()


def register_file_routes(
    app: FastAPI, require_auth: Callable[..., Any], may_listen: Callable[[WebSocket], Awaitable[bool]]
) -> None:
    guards = [Depends(require_auth)]

    @app.exception_handler(Refused)
    async def say_why(request: Request, exc: Refused) -> JSONResponse:
        return JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.exception_handler(RequestValidationError)
    async def say_what_is_wrong(request: Request, exc: RequestValidationError) -> JSONResponse:
        """Without what was sent. There can be a key in it, and an app can write down what it hears."""
        told = [{part: error[part] for part in ("type", "loc", "msg") if part in error} for error in exc.errors()]
        # Inside a mapping even the location contains what was sent. Name only the field.
        for error in told:
            if "loc" in error:
                error["loc"] = error["loc"][:2]
        return JSONResponse({"detail": jsonable_encoder(told)}, status_code=422)

    def files(request: Request) -> Files:
        found: Files = request.app.state.files
        return found

    def finder(request: Request) -> Finder:
        found: Finder = request.app.state.finder
        return found

    def keys(request: Request) -> Keys:
        found: Keys = request.app.state.keys
        return found

    def given(request: Request) -> Given:
        found: Given = request.app.state.agent.given
        return found

    def losses(request: Request) -> Losses:
        found: Losses = request.app.state.losses
        return found

    def asked(request: Request) -> Asked:
        found: Asked = request.app.state.asked
        return found

    def need_a_safe_way(request: Request) -> None:
        """A value goes along, from or to an app."""
        if not may_see_keys(request):
            raise Refused(403, words.KEYS_NEED_A_SAFE_WAY)

    def is_not_kept(response: Response) -> None:
        """An app that keeps answers on its disk would have the keys there too."""
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"

    guards.append(Depends(is_not_kept))
    look_guards = [*guards, allow("look")]
    all_guards = [*guards, allow("all")]
    with_values = [*all_guards, Depends(need_a_safe_way)]

    @app.get("/api/files/open", dependencies=look_guards)
    async def open_file(place: AnyPlace, path: str, request: Request, as_text: bool = False) -> dict[str, Any]:
        return await files(request).open(place, path, as_text=as_text, may_see=may_see_keys(request))

    @app.put("/api/files/save", dependencies=all_guards)
    async def save_file(place: AnyPlace, body: SaveRequest, request: Request) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        await _wait_for_watches(request.app.state)
        require_rights(request, "all")
        ids = await _affected_session_ids(request.app.state, place)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            return await files(request).save(
                place, body.path, body.text, body.based_on, body.base, may_see=may_see_keys(request)
            )

    @app.post("/api/files/new", dependencies=all_guards)
    async def new_file(place: OwnPlace, body: NewRequest, request: Request) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        ids = await _affected_session_ids(request.app.state, place)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            made = await files(request).new(place, body.path, body.text, is_folder=body.is_folder)
        finder(request).look_again()
        return made

    @app.post("/api/files/rename", dependencies=all_guards)
    async def rename_file(place: OwnPlace, body: RenameRequest, request: Request) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        ids = await _affected_session_ids(request.app.state, place)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            moved = await files(request).rename(place, body.path, body.to)
        finder(request).look_again()
        return moved

    @app.post("/api/files/delete", dependencies=all_guards)
    async def delete_file(place: OwnPlace, body: PathRequest, request: Request) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        ids = await _affected_session_ids(request.app.state, place)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            await recheck(request)
            gone = await files(request).delete(place, body.path)
        finder(request).look_again()
        return gone

    @app.post("/api/files/undo", dependencies=all_guards)
    async def undo_delete(
        body: UndoRequest, request: Request, session: str | None = None, project: str | None = None
    ) -> dict[str, Any]:
        if session is None and project is None:
            deleted = files(request)._deleted.get(body.undo)
            if deleted is not None:
                await _ensure_place_writable(request.app.state, deleted.place)
        place = await _own_place(await place_for(request, session, project))
        ids = await _affected_session_ids(request.app.state, place)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            back = await files(request).undo(body.undo, place)
        finder(request).look_again()
        return back

    @app.get("/api/files/dropped", dependencies=all_guards)
    async def dropped_lines(place: OwnPlace, request: Request) -> dict[str, Any]:
        return await files(request).dropped(place)

    @app.post("/api/files/dropped/{id}/back", dependencies=all_guards)
    async def bring_lines_back(place: OwnPlace, id: str, request: Request) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        await _wait_for_watches(request.app.state)
        require_rights(request, "all")
        ids = await _affected_session_ids(request.app.state, place)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            await recheck(request)
            return await files(request).bring_back(place, id)

    @app.delete("/api/files/dropped/{id}", dependencies=all_guards)
    async def let_lines_go(place: OwnPlace, id: str, request: Request) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        ids = await _affected_session_ids(request.app.state, place)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            await recheck(request)
            await files(request).let_go(place, id)
            return {}

    @app.get("/api/files/names", dependencies=look_guards)
    async def find_names(
        place: OwnPlace, request: Request, query: Annotated[str, Query(max_length=200)] = "",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict[str, Any]:  # fmt: skip
        return await finder(request).names(place, query, limit)

    @app.get("/api/files/words", dependencies=look_guards)
    async def find_words(
        place: OwnPlace, request: Request, query: Annotated[str, Query(max_length=1000)], case: bool = False,
        regex: bool = False, whole: bool = False, limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    ) -> dict[str, Any]:  # fmt: skip
        return await finder(request).words(place, query, is_case=case, is_regex=regex, is_whole=whole, limit=limit)

    @app.get("/api/files/folder", dependencies=look_guards)
    async def list_folder(place: OwnPlace, request: Request, path: str = "") -> dict[str, Any]:
        found = await finder(request).folder(place, path)
        if place.session and place.session.without_project and not path:
            came_along = await given(request).untouched(place.session)
            for entry in found["entries"]:
                entry["is_given"] = entry["name"] in came_along
        return found

    @app.post("/api/given", dependencies=all_guards)
    async def begin_file(body: GivenRequest, request: Request) -> dict[str, Any]:
        """A file that will go along with a message. Its parts follow, and then the message names it."""
        return await given(request).begin(body.name, body.size)

    @app.get("/api/given/{id}", dependencies=all_guards)
    async def how_much_came(id: str, request: Request) -> dict[str, Any]:
        return await given(request).add(id, 0, b"")

    @app.put("/api/given/{id}", dependencies=all_guards)
    async def add_part(id: str, request: Request, at: Annotated[int, Query(ge=0)] = 0) -> dict[str, Any]:
        part = bytearray()
        async for piece in request.stream():
            part += piece
            if len(part) > MOST_AT_ONCE:
                raise Refused(413, words.MESSAGE_TOO_LARGE)
        return await given(request).add(id, at, bytes(part))

    @app.delete("/api/given/{id}", dependencies=all_guards)
    async def drop_file(id: str, request: Request) -> dict[str, Any]:
        await given(request).drop(id)
        return {"deleted": True}

    @app.get("/api/env", dependencies=look_guards)
    async def names_and_values(place: OwnPlace, request: Request) -> dict[str, Any]:
        return await keys(request).page(place)

    @app.post("/api/env/show", dependencies=with_values)
    async def show_value(place: OwnPlace, body: ShowKeyRequest, request: Request) -> dict[str, Any]:
        return {"value": await keys(request).show(place, body.path, body.name)}

    @app.post("/api/env/save", dependencies=all_guards)
    async def save_values(place: OwnPlace, body: SaveKeysRequest, request: Request) -> dict[str, Any]:
        if body.set:
            need_a_safe_way(request)
        await _ensure_place_writable(request.app.state, place)
        await _ensure_env_spread_writable(request.app.state, place, everywhere=body.everywhere)
        await _wait_for_watches(request.app.state)
        require_rights(request, "all")
        ids = await _affected_session_ids(
            request.app.state, place, env_spread=True, everywhere=body.everywhere
        )
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            await _ensure_env_spread_writable(request.app.state, place, everywhere=body.everywhere)
            return await keys(request).save(
                place, body.path, body.set, remove=body.remove, take=body.take, everywhere=body.everywhere,
                only_new=body.only_new,
            )  # fmt: skip

    @app.post("/api/env/paste", dependencies=with_values)
    async def paste_values(place: OwnPlace, body: PasteKeysRequest, request: Request) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        await _ensure_env_spread_writable(request.app.state, place)
        await _wait_for_watches(request.app.state)
        require_rights(request, "all")
        ids = await _affected_session_ids(request.app.state, place, env_spread=True)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            await _ensure_env_spread_writable(request.app.state, place)
            return await keys(request).paste(place, body.path, body.text, body.replaces)

    @app.post("/api/env/make", dependencies=all_guards)
    async def make_from_example(place: OwnPlace, body: MakeKeysRequest, request: Request) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        await _ensure_env_spread_writable(request.app.state, place)
        await _wait_for_watches(request.app.state)
        require_rights(request, "all")
        ids = await _affected_session_ids(request.app.state, place, env_spread=True)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            await _ensure_env_spread_writable(request.app.state, place)
            return await keys(request).make(place, body.path)

    @app.get("/api/env/kept", dependencies=look_guards)
    async def kept_keys(place: OwnPlace, request: Request) -> list[dict[str, Any]]:
        return await losses(request).list(place)

    @app.post("/api/env/kept/{id}/back", dependencies=all_guards)
    async def put_back_keys(
        place: OwnPlace, id: str, body: PutBackKeysRequest, request: Request
    ) -> dict[str, Any]:
        await _ensure_place_writable(request.app.state, place)
        await _ensure_env_spread_writable(request.app.state, place)
        await _wait_for_watches(request.app.state)
        require_rights(request, "all")
        ids = await _affected_session_ids(request.app.state, place, env_spread=True)
        async with _session_locks(request.app.state, ids):
            await _ensure_place_writable(request.app.state, place)
            await _ensure_env_spread_writable(request.app.state, place)
            await recheck(request)
            return await losses(request).back(place, id, body.names)

    @app.post("/api/secrets/{id}", dependencies=with_values)
    async def answer_secret(id: str, body: AnswerSecretRequest, request: Request) -> dict[str, Any]:
        pending = asked(request)._cards.get(id)
        if pending is not None and (reason := _session_move_lock(request.app.state, pending.session_id)):
            raise Refused(409, reason)
        await _wait_for_watches(request.app.state)
        require_rights(request, "all")
        pending = asked(request)._cards.get(id)
        ids: list[str] = []
        if pending is not None:
            pending_session = await request.app.state.db.get_session(pending.session_id)
            if pending_session is not None:
                ids = await _affected_session_ids(
                    request.app.state,
                    Place(pending_session.workspace_path, pending_session),
                    env_spread=True,
                )
            else:
                ids = [pending.session_id]
        async with _session_locks(request.app.state, ids):
            pending = asked(request)._cards.get(id)
            if pending is not None and (
                reason := _session_move_lock(request.app.state, pending.session_id)
            ):
                raise Refused(409, reason)
            await asked(request).answer(id, body.value, refused=body.refused)
            return {}

    @app.websocket(FILES_SOCKET, dependencies=[allow("look")])
    async def files_socket(websocket: WebSocket) -> None:
        if not await may_listen(websocket):
            return
        await websocket.accept()
        state = websocket.app.state
        page = state.files.connect(websocket)
        state.live_sockets.add(websocket)
        try:
            while True:
                payload = await websocket.receive_json()
                await hear(websocket, page, payload)
        except (WebSocketDisconnect, WebSocketDisconnected, asyncio.CancelledError):
            pass
        finally:
            state.files.disconnect(page, websocket)
            state.live_sockets.discard(websocket)
