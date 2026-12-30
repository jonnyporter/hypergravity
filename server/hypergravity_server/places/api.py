"""HTTP and WebSocket routes for Places and single-port preview tunnels."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import __version__, model_wire, words
from . import hosted
from .answers import lend
from ..config import ConfigError
from ..rights import allow
from .bundle import BundleError, BundleSpec, RemoveError, install_confirm_facts
from .move import (
    AbortMoveRequest,
    FinalizeMoveRequest,
    MoveError,
    MoveManager,
    MoveSessionRequest,
    ReceiveMoveRequest,
    ReclaimSessionRequest,
)
from .client import parse_pairing_uri
from .registry import PlaceRegistry
from .ssh import SshError
from .tunnels import TunnelError, TunnelManager, serve_tunnel_websocket

Guard = Callable[..., Awaitable[None]]
WsGuard = Callable[[WebSocket], Awaitable[bool]]


class AddMacRequest(BaseModel):
    uri: str = Field(repr=False)


class AddSshPlaceRequest(BaseModel):
    host: str
    name: str | None = None


class InstallHelperRequest(BaseModel):
    confirmed: bool = False
    bundle_path: str | None = None
    sha256: str | None = None
    version: str | None = None
    os: str | None = None
    arch: str | None = None


class OpenTunnelRequest(BaseModel):
    port: Annotated[int, Field(strict=True)]
    session_id: str | None = None


def _ssh_status_code(error: SshError) -> int:
    if error.kind in ("invalid_host", "unsupported"):
        return 400
    if error.kind in ("host_key", "auth"):
        return 403
    return 502


def register_places_routes(
    app: FastAPI,
    require_auth: Guard,
    require_this_mac: Guard,
    socket_is_allowed: WsGuard,
) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    all_guards = [Depends(require_auth), allow("all")]
    mac_guards = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    def _registry(request: Request) -> PlaceRegistry:
        return request.app.state.places

    def _tunnels(request: Request) -> TunnelManager:
        return request.app.state.tunnels

    def _moves(request: Request) -> MoveManager:
        return request.app.state.moves

    @app.get("/api/places", dependencies=look_guards)
    async def list_places(request: Request) -> dict[str, Any]:
        return {"places": await _registry(request).list_places(refresh=True)}

    @app.get("/api/places/{place_id}", dependencies=look_guards)
    async def get_place(place_id: str, request: Request) -> dict[str, Any]:
        place = await _registry(request).get_place(place_id, refresh=True)
        if place is None:
            raise HTTPException(status_code=404, detail=words.PLACE_NOT_FOUND)
        return place

    @app.get("/api/places/{place_id}/sessions", dependencies=mac_guards)
    async def hosted_sessions(
        place_id: str, request: Request, session_id: str | None = Query(default=None, pattern=hosted.IDENTIFIER),
    ) -> JSONResponse:
        body = await hosted.read(_registry(request), place_id, session_id)
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.post("/api/places/{place_id}/sessions", dependencies=mac_guards)
    async def work_there(
        place_id: str, request: Request, body: hosted.Start | hosted.Send | hosted.Stop,
    ) -> dict[str, str]:
        return await hosted.change(_registry(request), place_id, body)

    @app.post("/api/places/mac", dependencies=mac_guards)
    async def add_mac(body: AddMacRequest, request: Request) -> dict[str, Any]:
        registry = _registry(request)
        try:
            peer_id = parse_pairing_uri(body.uri)["server_id"]
            if (
                not peer_id or peer_id == request.app.state.config.server_id
                or registry.place_kind(peer_id) is not None
            ):
                raise ValueError
            peer = registry.add_peer_from_uri(body.uri)
        except (ConfigError, ValueError, OSError):
            # Never include the invitation in an error.
            raise HTTPException(400, "Couldn’t add the computer. Check the pairing link.") from None  # words: draft
        return registry._peer_dict(peer, include_detail=True)

    @app.post("/api/places/ssh", dependencies=mac_guards)
    async def add_ssh_place(body: AddSshPlaceRequest, request: Request) -> dict[str, Any]:
        try:
            return await _registry(request).add_ssh_place(body.host, name=body.name)
        except SshError as exc:
            raise HTTPException(status_code=_ssh_status_code(exc), detail=str(exc)) from exc
        except (ConfigError, OSError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/places/{place_id}/install", dependencies=mac_guards)
    async def install_place_helper(
        place_id: str,
        body: InstallHelperRequest,
        request: Request,
    ) -> Any:
        registry = _registry(request)
        ssh_place = registry.get_ssh_place(place_id)
        if ssh_place is None:
            if registry.place_kind(place_id) is None:
                raise HTTPException(status_code=404, detail=words.PLACE_NOT_FOUND)
            raise HTTPException(status_code=400, detail=words.NOT_SSH_PLACE)
        if ssh_place.os == "windows":
            raise HTTPException(status_code=400, detail=words.WINDOWS_SSH)
        if not body.confirmed:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": words.INSTALL_CONFIRM_REQUIRED,
                    "confirm": install_confirm_facts(ssh_place.host, body.version or __version__),
                },
            )
        bundle: BundleSpec | None = None
        if body.bundle_path is not None:
            if not (body.sha256 and body.version and body.os and body.arch):
                raise HTTPException(
                    status_code=422,
                    detail="Bundle installs need bundle_path, sha256, version, os, and arch.",
                )
            bundle = BundleSpec(
                version=body.version,
                os=body.os,
                arch=body.arch,
                archive_path=Path(body.bundle_path),
                sha256=body.sha256,
            )
        try:
            return await registry.install_helper(place_id, bundle=bundle, confirmed=True)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except BundleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SshError as exc:
            raise HTTPException(status_code=_ssh_status_code(exc), detail=str(exc)) from exc

    @app.delete("/api/places/{place_id}/helper", dependencies=mac_guards)
    async def remove_place_helper(
        place_id: str,
        request: Request,
        confirmed: bool = Query(default=False),
    ) -> dict[str, Any]:
        registry = _registry(request)
        if registry.get_ssh_place(place_id) is None:
            if registry.place_kind(place_id) is None:
                raise HTTPException(status_code=404, detail=words.PLACE_NOT_FOUND)
            raise HTTPException(status_code=400, detail=words.NOT_SSH_PLACE)
        if not confirmed:
            raise HTTPException(status_code=409, detail=words.REMOVE_CONFIRM_REQUIRED)
        await _tunnels(request).close_for_place(place_id)
        try:
            return await registry.remove_helper(place_id, confirmed=True)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RemoveError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except BundleError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.delete("/api/places/{place_id}", dependencies=mac_guards)
    async def forget_place(place_id: str, request: Request) -> dict[str, Any]:
        await _tunnels(request).close_for_place(place_id)
        try:
            removed = await _registry(request).forget_place(place_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail=words.PLACE_NOT_FOUND)
        return {"deleted": True, "id": place_id}

    @app.post("/api/places/{place_id}/ports", dependencies=all_guards)
    async def open_place_port(
        place_id: str,
        body: OpenTunnelRequest,
        request: Request,
    ) -> dict[str, Any]:
        try:
            return await _tunnels(request).open_tunnel(
                place_id,
                body.port,
                session_id=body.session_id,
            )
        except TunnelError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.delete("/api/places/{place_id}/ports/{tunnel_id}", dependencies=all_guards)
    async def close_place_port(
        place_id: str,
        tunnel_id: str,
        request: Request,
    ) -> dict[str, Any]:
        closed = await _tunnels(request).close_tunnel(place_id, tunnel_id)
        if not closed:
            raise HTTPException(status_code=404, detail=words.TUNNEL_NOT_FOUND)
        return {"closed": True, "id": tunnel_id}

    @app.websocket(model_wire.PATH, dependencies=[allow("all")])
    async def answer(websocket: WebSocket) -> None:
        if await socket_is_allowed(websocket):
            await lend(websocket, websocket.app.state.lmstudio)

    @app.websocket("/ws/places/tunnel/{port}", dependencies=[allow("all")])
    async def place_tunnel_websocket(websocket: WebSocket, port: str) -> None:
        if not await socket_is_allowed(websocket):
            return
        await serve_tunnel_websocket(websocket, port, websocket.app.state.config.port)

    @app.post("/api/sessions/{session_id}/move", dependencies=all_guards)
    async def move_session(
        session_id: str,
        body: MoveSessionRequest,
        request: Request,
    ) -> Any:
        try:
            if not body.confirm:
                raise MoveError(409, words.MOVE_CONFLICT)
            # Lock only the local state transition inside move_session, never network I/O,
            # so concurrent writes get 409 immediately while transferring or awaiting finalize.
            return await _moves(request).move_session(
                session_id,
                body.place_id,
                target_path=body.target_path,
                session_lock=request.app.state.steps.lock_for(session_id),
            )
        except MoveError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_content())

    @app.post("/api/sessions/{session_id}/move/reclaim", dependencies=all_guards)
    async def reclaim_session(
        session_id: str,
        request: Request,
        body: ReclaimSessionRequest | None = None,
    ) -> Any:
        try:
            if body is not None and not body.fork:
                raise MoveError(409, words.MOVE_CONFLICT)
            return await _moves(request).reclaim_session(
                session_id,
                title=body.title if body is not None else None,
                session_lock=request.app.state.steps.lock_for(session_id),
            )
        except MoveError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_content())

    @app.post("/api/places/move/receive", dependencies=all_guards)
    async def receive_move(body: ReceiveMoveRequest, request: Request) -> Any:
        try:
            return await _moves(request).receive_move(
                body,
                caller_device_id=request.scope.get("phone"),
                caller_device_kind=request.scope.get("device_kind"),
            )
        except MoveError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_content())

    @app.post("/api/places/move/finalize", dependencies=all_guards)
    async def finalize_move(body: FinalizeMoveRequest, request: Request) -> Any:
        try:
            return await _moves(request).finalize_move(
                body,
                caller_device_id=request.scope.get("phone"),
                caller_device_kind=request.scope.get("device_kind"),
            )
        except MoveError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_content())

    @app.post("/api/places/move/abort", dependencies=all_guards)
    async def abort_move(body: AbortMoveRequest, request: Request) -> Any:
        try:
            return await _moves(request).abort_move(
                body,
                caller_device_id=request.scope.get("phone"),
                caller_device_kind=request.scope.get("device_kind"),
            )
        except MoveError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_content())
