"""What the apps and `hyg` can ask for about the work in other apps. `docs/plan/computer.md` says what a screen gets."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, model_validator

from ..git_api import Session
from ..rights import allow as scope, require_rights, writable_session
from ..models import SessionSummary
from . import words
from .allowed import WITHOUT_PROJECT, Until
from .computer import Computer, in_short
from .desk import Project
from .hands import HandsGone, HandsProblem

# What is in a window is nobody else's business, so nothing on the way keeps it.
_UNKEPT = {"Cache-Control": "no-store"}


class AskForPermission(BaseModel):
    ask: Literal["accessibility", "screen"]


class Switch(BaseModel):
    is_on: bool | None = None
    strict: bool | None = None

    @model_validator(mode="after")
    def _says_something(self) -> Switch:
        if self.is_on is None and self.strict is None:
            raise ValueError("is_on or strict")
        return self


class SwitchHere(BaseModel):
    is_on: bool | None = None
    asks: Literal["each", "serious", "never"] | None = None

    @model_validator(mode="after")
    def _says_something(self) -> SwitchHere:
        if self.is_on is None and self.asks is None:
            raise ValueError("is_on or asks")
        return self


class Revoke(BaseModel):
    owner: str
    until: Until
    what: str


class Front(BaseModel):
    app: str | None = Field(max_length=300)
    live: bool = False
    strict: bool | None = None


class Allow(BaseModel):
    until: Literal["session", "project"]


def _of(request: Request) -> Computer:
    computer: Computer = request.app.state.computer
    return computer


Its = Annotated[Computer, Depends(_of)]


async def _tried[T](work: Coroutine[Any, Any, T]) -> T:
    try:
        return await work
    except HandsGone as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HandsProblem as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _about(computer: Computer, ask: str | None = None, need: str | None = None) -> dict[str, Any]:
    if not computer.hands.is_there:
        return {"is_there": False, "is_on": False, "asks": computer.allowed.asks, "text": words.NO_HANDS, "permissions": []}
    given = await _tried(computer.permissions(ask, need=need))
    permissions = [
        {"name": name, "is_given": given[name], "is_needed": name == "accessibility", "title": title, "text": text}
        for name, (title, text) in words.PERMISSIONS.items()
    ]
    return {
        "is_there": True, "is_on": computer.allowed.is_on_here, "asks": computer.allowed.asks, "text": "", "permissions": permissions,
    }


def _shown(computer: Computer, session: SessionSummary) -> dict[str, Any]:
    return {**computer.state(session.id), "allowed": computer.allowed.all(session.id, Project.of(session).home)}


def register_computer_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    guards = [Depends(require_auth), scope("look")]
    changes = [Depends(require_auth), scope("all"), Depends(writable_session)]

    local = [Depends(require_auth), scope("mac_only")]

    @app.get("/api/computer/learned", dependencies=local)
    async def learned(computer: Its) -> dict[str, Any]:
        return {"learned": computer.learned.rows()}

    @app.delete("/api/computer/learned/{id}", dependencies=local)
    async def forget(id: str, computer: Its) -> dict[str, Any]:
        computer.learned.forget(id)
        return await learned(computer)

    @app.get("/api/computer/active", dependencies=local)
    async def active(computer: Its, wait: bool = False) -> dict[str, Any]:
        # An idle Mac can wait for the first step without asking several times a second.
        if wait and not computer.active():
            computer.began.clear()
            try:
                await asyncio.wait_for(computer.began.wait(), timeout=8)
            except TimeoutError:
                pass
        return {"active": computer.active()}

    @app.post("/api/computer/stop", dependencies=local)
    async def stop(computer: Its) -> dict[str, Any]:
        await computer.stop_all()
        return {"active": computer.active()}

    @app.get("/api/computer/grants", dependencies=local)
    async def grants(request: Request, computer: Its) -> dict[str, Any]:
        owners = {}
        rows = []
        for owner, allowed in computer.allowed.grants():
            project, title = owner, ""
            if allowed["until"] != "project":
                if owner not in owners:
                    owners[owner] = await request.app.state.db.get_session(owner, include_deleted=True)
                session = owners[owner]
                project, title = (Project.of(session).home, session.title) if session else ("", owner)
            elif owner == WITHOUT_PROJECT:
                title = words.WITHOUT_PROJECT
            rows.append({"owner": owner, "project": project, "title": title, "allowed": allowed})
        return {"grants": rows}

    @app.post("/api/computer/revoke", dependencies=local)
    async def revoke(request: Request, body: Revoke, computer: Its) -> dict[str, Any]:
        session, project = ("", body.owner) if body.until == "project" else (body.owner, "")
        await _tried(computer.forbid(session, project, body.what, body.until))
        return await grants(request, computer)

    @app.get("/api/computer", dependencies=guards)
    async def get_computer(computer: Its, need: Literal["accessibility", "screen"] | None = None) -> dict[str, Any]:
        """Whether agents can work in other apps here, and what macOS still has to allow."""
        return await _about(computer, need=need)

    @app.patch("/api/computer", dependencies=[Depends(require_auth), scope("all")])
    async def switch_here(body: SwitchHere, computer: Its) -> dict[str, Any]:
        """The switch for this whole Mac, and how much agents ask. Off ends all work in apps at once."""
        if body.asks is not None:
            computer.ask(body.asks)
        if body.is_on is not None:
            computer.switch_here(body.is_on)
        return await _about(computer)

    @app.post("/api/computer/permissions", dependencies=[Depends(require_auth), scope("mac_only")])
    async def ask_for_permission(body: AskForPermission, computer: Its) -> dict[str, Any]:
        """Brings up the question of macOS, so somebody has to sit in front of it."""
        return await _about(computer, body.ask)

    @app.get("/api/computer/apps", dependencies=guards)
    async def find_apps(computer: Its, search: Annotated[str, Query(max_length=200)] = "") -> dict[str, Any]:
        found = await _tried(computer.apps(search or None))
        return {"apps": [{key: app[key] for key in ("id", "name", "is_running")} for app in found]}

    @app.get("/api/sessions/{session_id}/computer", dependencies=guards)
    async def get_work(session: Session, computer: Its, last: Annotated[int, Query(ge=0, le=2_000)] = 200) -> dict[str, Any]:
        steps = computer.desk(session.id).record.steps(last) if last else []
        return {**_shown(computer, session), "steps": [in_short(step) for step in steps]}

    @app.patch("/api/sessions/{session_id}/computer", dependencies=changes)
    async def switch(request: Request, session: Session, body: Switch, computer: Its) -> dict[str, Any]:
        if body.strict is not None:
            require_rights(request, "mac_only")
            await _tried(computer.set_strict(session.id, body.strict))
        if body.is_on is not None:
            computer.switch(session.id, body.is_on)
        return _shown(computer, session)

    @app.post("/api/sessions/{session_id}/computer/front", dependencies=[Depends(require_auth), scope("mac_only")])
    async def take_over(session: Session, body: Front, computer: Its) -> dict[str, Any]:
        """Somebody at this Mac gives it to this session, or takes it back."""
        stopping = body.app is None and session.id in computer.live
        if body.live and body.strict is not None and session.id in computer.live:
            await _tried(computer.set_strict(session.id, body.strict))
        computer.take_over(session.id, body.app, live=body.live, strict=body.strict)
        if stopping:
            await computer.stop_session(session.id)
        return _shown(computer, session)

    @app.put("/api/sessions/{session_id}/computer/allowed/{what}", dependencies=changes)
    async def allow(session: Session, what: str, body: Allow, computer: Its) -> dict[str, Any]:
        """An app that the person allows before anybody asks."""
        found = next((app for app in await _tried(computer.apps(what)) if app["id"].casefold() == what.casefold()), None)
        if found is None:
            raise HTTPException(status_code=404, detail=words.NO_SUCH_APP)
        computer.allow(session.id, Project.of(session).home, found, body.until)
        return _shown(computer, session)

    @app.delete("/api/sessions/{session_id}/computer/allowed/{what:path}", dependencies=changes)
    async def forbid(session: Session, what: str, computer: Its) -> dict[str, Any]:
        await _tried(computer.forbid(session.id, Project.of(session).home, what))
        return _shown(computer, session)

    @app.get("/api/sessions/{session_id}/computer/pictures/{name}", dependencies=guards)
    async def get_picture(session: Session, name: str, computer: Its) -> Response:
        path = computer.desk(session.id).record.file(f"pictures/{name}")
        if path is None:
            raise HTTPException(status_code=404, detail="This picture is not there any more.")
        return Response(await asyncio.to_thread(path.read_bytes), media_type="image/jpeg", headers=_UNKEPT)

    @app.get("/api/sessions/{session_id}/computer/picture", dependencies=guards)
    async def get_picture_now(session: Session, computer: Its) -> Response:
        """The window it works in, as it is at this moment. It is not kept."""
        picture = await _tried(computer.desk(session.id).picture_now())
        return Response(picture, media_type="image/jpeg", headers=_UNKEPT)
