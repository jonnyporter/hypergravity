"""The owner's phone. Mac check never asks for a picture or for permission."""

from __future__ import annotations

import base64
import time
from collections.abc import Callable
from typing import Any, Literal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.requests import HTTPConnection
from pydantic import BaseModel, Field

from . import words
from .agents.checks import AGENT_NAMES
from .computer.computer import Computer
from .computer.hands import HandsProblem
from .config import ConfigError
from .db import Database
from .disk_space import free_bytes
from .rights import ALL, allow, caller_rights
from .screen_stream import Grant, Screens, unpack

_FACTS = ("locked", "battery", "lid_closed", "question", "recording", "accessibility")


def phone(connection: HTTPConnection) -> str | None:
    device = connection.scope.get("phone")
    devices = connection.app.state.devices
    if (device and devices and caller_rights(connection) == ALL
            and devices.kind_of(device) == "phone"):
        return device
    return None


async def check_mac(db: Database, computer: Computer, running: Callable[[str], bool]) -> dict[str, Any]:
    try:
        read = await computer.mac_check()
    except HandsProblem:
        read = {}
    facts: dict[str, Any] = {key: read[key] for key in _FACTS if type(read.get(key)) is bool}
    free = free_bytes(db.db_path)
    if free is not None:
        facts["low_disk"] = free < 5 * 1024**3

    sessions = await db.list_sessions()
    active = {item.id for item in sessions if running(item.id)}
    waiting = []
    for item in sessions:
        reasons = []
        if item.has_pending_approval:
            reasons.extend(a.summary for a in await db.list_pending_approvals(item.id))
        if item.has_pending_question:
            reasons.extend(q.question for q in await db.list_pending_questions(item.id))
        if not reasons and item.id in active:
            current = computer.state(item.id)
            if current["waits_for"] and current["now"]:
                reasons.append(current["now"])
        for reason in reasons:
            # Strip known values before shortening a question. No tool parameters or pictures.
            line = computer.scrub(item.id, reason)
            name = item.model_id if item.agent_id == "local" else AGENT_NAMES.get(item.agent_id, item.agent_id)
            waiting.append({"session": item.id, "agent": computer.scrub(item.id, name),
                            "why": " ".join(line.split())[:180]})
    return {**facts, "busy": bool(active), "waiting": waiting}


class PublicKey(BaseModel, extra="forbid"):
    key: str = Field(max_length=100)

    def decode(self) -> ec.EllipticCurvePublicKey:
        try:
            raw = unpack(self.key)
            if len(raw) != 65:
                raise ValueError
            return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        except ValueError:
            raise HTTPException(422, words.SURE_UNAVAILABLE) from None


class Decision(PublicKey):
    device: str
    mode: Literal["see", "control"]
    when: int = Field(gt=0)
    epoch: str = Field(pattern=r"^[a-f0-9]{32}$")


def require_app(request: Request) -> None:
    callers = request.app.state.callers
    if not callers or callers.is_app(*(request.client or ("", 0))) is not True:
        raise HTTPException(403, words.MAC_ONLY)


class Choice(BaseModel, extra="forbid"):
    mode: Literal["off", "see", "control"]


def register_screen_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    screens = app.state.screen = Screens()
    app.state.devices.on_screen_revoke = screens.forget
    guards = [Depends(require_auth), allow("all")]
    mac = [Depends(require_auth), allow("mac_only")]

    @app.get("/api/screen/check", dependencies=guards)
    async def check(request: Request, response: Response) -> dict[str, Any]:
        device = phone(request)
        if not device:
            raise HTTPException(403, words.INSUFFICIENT_RIGHTS)
        facts = await check_mac(app.state.db, app.state.computer, app.state.agent.is_running)
        if phone(request) != device:
            raise HTTPException(403, words.INSUFFICIENT_RIGHTS)
        response.headers["Cache-Control"] = "no-store"
        return {**facts, **screens.status(device)}

    @app.post("/api/screen/key", dependencies=guards)
    async def prepare(request: Request, body: PublicKey) -> dict[str, bool]:
        device = phone(request)
        if not device:
            raise HTTPException(403, words.INSUFFICIENT_RIGHTS)
        key = body.decode()
        before = screens.grants.get(device)
        if before and before.key != key and before.mode != "off":
            raise HTTPException(409, words.SURE_CHANGED)
        if not before or before.key != key:
            screens.forget(device)
            screens.grants[device] = Grant(key)
        return {"prepared": True}

    @app.post("/api/screen/restore", dependencies=mac)
    async def restore(request: Request, body: Decision) -> dict[str, bool]:
        require_app(request)
        devices, device = app.state.devices, body.device
        if (devices.kind_of(device) != "phone" or devices.rights_of(device) != ALL
                or devices.screen_epoch(device) != body.epoch):
            return {"kept": False}
        key = body.decode()
        current = screens.grants.get(device)
        if current and current.mode != "off":
            return {"kept": current.key == key and current.mode == body.mode}
        screens.forget(device)
        screens.grants[device] = Grant(key, body.mode)
        return {"kept": True}

    @app.get("/api/screen/{device}", dependencies=mac)
    async def status(device: str, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return screens.status(device)

    @app.patch("/api/screen/{device}", dependencies=mac)
    async def grant(request: Request, response: Response, device: str, body: Choice) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        devices = app.state.devices
        current = screens.grants.get(device)
        if body.mode != "off":
            require_app(request)
            if not getattr(request.state, "receipt", None):
                raise HTTPException(403, words.MAC_ONLY)
            if not current or devices.kind_of(device) != "phone" or devices.rights_of(device) != ALL:
                raise HTTPException(409, words.SURE_CHANGED)
        elif devices.kind_of(device) != "phone":
            return screens.status(device)
        screens.forget(device)
        try:
            epoch = devices.change_screen_epoch(device)
        except (ConfigError, OSError):
            raise HTTPException(503, words.SURE_UNAVAILABLE) from None
        if current:
            screens.grants[device] = Grant(current.key, body.mode)
            if body.mode != "off":
                raw = current.key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
                decision = Decision(device=device, mode=body.mode, key=base64.b64encode(raw).decode(),
                                    when=int(time.time()), epoch=epoch)
                return {**screens.status(device), "decision": decision.model_dump()}
        return screens.status(device)

    @app.websocket("/ws/screen", dependencies=[allow("all")])
    async def view(ws: WebSocket) -> None:
        await screens.connect(ws, phone(ws))
