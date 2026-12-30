"""HTTP routes for web settings, MCP servers, skills, and session taint reset."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from . import words
from .clients import is_this_mac
from .rights import allow, writable_session
from .git_api import Session
from .models import Work
from .platform import desktop
from .projects import Project
from .tools_store import AuthKind, Scope, ToolMode, ToolsError, ToolsStore, Transport, WebProvider
from .work_api import as_it_is_now

Guard = Callable[..., Awaitable[None]]
_NO_STORE = {"Cache-Control": "no-store"}
_SECRET_FIELDS = frozenset({"key", "clear", "header", "value", "env"})


class WebPatchRequest(BaseModel):
    enabled: bool | None = None
    provider: WebProvider | None = None
    custom_url: str | None = None
    allowed_domains: list[str] | None = None
    blocked_domains: list[str] | None = None


class WebSecretRequest(BaseModel):
    key: str | None = Field(default=None, max_length=16384, repr=False)
    clear: bool = False


class ToolPolicyPatch(BaseModel):
    mode: ToolMode | None = None
    enabled: bool | None = None


class ServerCreateRequest(BaseModel):
    name: str
    transport: Transport
    command: str | None = None
    args: list[str] | None = None
    env_keys: list[str] | None = None
    url: str | None = None
    header_name: str | None = None
    auth_kind: AuthKind | None = None
    client_id: str | None = None
    scope: Scope = "global"
    projects: list[str] | None = None
    timeout_seconds: int | None = None
    enabled: bool = True


class ServerPatchRequest(BaseModel):
    name: str | None = None
    transport: Transport | None = None
    command: str | None = None
    args: list[str] | None = None
    env_keys: list[str] | None = None
    url: str | None = None
    header_name: str | None = None
    auth_kind: AuthKind | None = None
    client_id: str | None = None
    scope: Scope | None = None
    projects: list[str] | None = None
    timeout_seconds: int | None = None
    enabled: bool | None = None
    tool_policies: dict[str, ToolPolicyPatch] | None = None


class ServerSecretRequest(BaseModel):
    header: str | None = Field(default=None, max_length=256)
    value: str | None = Field(default=None, max_length=16384, repr=False)
    env: dict[str, str] | None = Field(default=None, repr=False)


class SkillPatchRequest(BaseModel):
    enabled: bool | None = None
    is_hidden: bool | None = None
    scope: Scope | None = None
    projects: list[str] | None = None


class SkillFolderRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


def _is_mac_request(request: Request) -> bool:
    return "phone" not in request.scope and is_this_mac(request.client.host if request.client else None)


def _no_store_error(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail}, headers=_NO_STORE)


async def _known_projects(request: Request) -> list[str]:
    state = request.app.state
    sessions = await state.db.list_sessions()
    return list(dict.fromkeys(os.path.realpath(state.work.project_of(session)) for session in sessions))


async def _checked_project(request: Request, raw_project: str | None) -> str | None:
    if raw_project is None:
        return None
    folder = Path(raw_project).expanduser()
    if not folder.is_absolute():
        raise HTTPException(status_code=400, detail=words.NO_SUCH_FOLDER)
    real = os.path.realpath(str(folder))
    if not _is_mac_request(request):
        known = await _known_projects(request)
        if real not in known:
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
    if not folder.is_dir():
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
    return real


async def _parse_secret_body[T: BaseModel](request: Request, model: type[T]) -> T | JSONResponse:
    try:
        raw = await request.json()
    except (ValueError, UnicodeDecodeError):
        return _no_store_error(422, "Invalid request body.")  # words: draft
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        loc = first.get("loc") or ()
        field = str(loc[0]) if loc else ""
        # Never echo validation input or nested keys because they may hold submitted secrets.
        detail = f"Invalid value for {field}." if field in _SECRET_FIELDS else "Invalid request body."  # words: draft
        return _no_store_error(422, detail)


async def prune_allowed_tools(db: Any, projects: Any, server_id: str, tool_names: list[str] | None = None) -> None:
    names = set(tool_names) if tool_names is not None else None
    saved = await db.load_projects()
    for path in saved:
        def _drop(current: Project) -> Project:
            kept = [
                entry for entry in current.always_allowed_tools
                if entry.server_id != server_id or (names is not None and entry.tool_name not in names)
            ]
            if len(kept) == len(current.always_allowed_tools):
                return current
            return current.model_copy(update={"always_allowed_tools": kept})

        await projects.update(path, _drop)


async def _prune_allowed_tools(request: Request, server_id: str, tool_names: list[str] | None = None) -> None:
    await prune_allowed_tools(request.app.state.db, request.app.state.projects, server_id, tool_names)


def register_tools_routes(app: FastAPI, require_auth: Guard, require_this_mac: Guard) -> None:
    guards = [Depends(require_auth)]
    view = [*guards, allow("look")]
    change = [*guards, allow("all")]
    only_here = [*guards, Depends(require_this_mac), allow("mac_only")]

    def store(request: Request) -> ToolsStore:
        found: ToolsStore = request.app.state.tools
        return found

    @app.get("/api/tools", dependencies=view)
    async def get_tools(
        request: Request,
        response: Response,
        project: str | None = Query(default=None, max_length=4096),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        checked = await _checked_project(request, project)
        return await store(request).snapshot(checked)

    @app.patch("/api/tools/web", dependencies=change)
    async def patch_web(body: WebPatchRequest, request: Request) -> dict[str, Any]:
        try:
            return await store(request).update_web(
                fields_set=body.model_fields_set,
                enabled=body.enabled,
                provider=body.provider,
                custom_url=body.custom_url,
                allowed_domains=body.allowed_domains,
                blocked_domains=body.blocked_domains,
                is_mac=_is_mac_request(request),
            )
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/tools/web/secret", dependencies=change)
    async def set_web_secret(request: Request) -> JSONResponse:
        parsed = await _parse_secret_body(request, WebSecretRequest)
        if isinstance(parsed, JSONResponse):
            return parsed
        try:
            result = await store(request).set_web_secret(key=parsed.key, clear=parsed.clear)
        except ToolsError as exc:
            return _no_store_error(exc.status_code, str(exc))
        return JSONResponse(status_code=200, content=result, headers=_NO_STORE)

    @app.get("/api/tools/servers/{id}", dependencies=view)
    async def get_server(id: str, request: Request) -> JSONResponse:
        try:
            result = await store(request).server_view(id, detail=True)
        except ToolsError as exc:
            return _no_store_error(exc.status_code, str(exc))
        return JSONResponse(status_code=200, content=result, headers=_NO_STORE)

    @app.post("/api/tools/servers", dependencies=change, status_code=201)
    async def create_server(body: ServerCreateRequest, request: Request) -> dict[str, Any]:
        try:
            return await store(request).create_server(
                fields_set=body.model_fields_set,
                name=body.name,
                transport=body.transport,
                command=body.command,
                args=body.args,
                env_keys=body.env_keys,
                url=body.url,
                header_name=body.header_name,
                auth_kind=body.auth_kind,
                client_id=body.client_id,
                scope=body.scope,
                projects=body.projects,
                timeout_seconds=body.timeout_seconds,
                enabled=body.enabled,
                is_mac=_is_mac_request(request),
            )
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.patch("/api/tools/servers/{id}", dependencies=change)
    async def patch_server(id: str, body: ServerPatchRequest, request: Request) -> dict[str, Any]:
        policies = (
            {name: patch.model_dump(exclude_none=True) for name, patch in body.tool_policies.items()}
            if body.tool_policies is not None
            else None
        )
        tools = store(request)
        try:
            view, reset_all, pruned = await tools.update_server(
                id,
                fields_set=body.model_fields_set,
                name=body.name,
                transport=body.transport,
                command=body.command,
                args=body.args,
                env_keys=body.env_keys,
                url=body.url,
                header_name=body.header_name,
                auth_kind=body.auth_kind,
                client_id=body.client_id,
                scope=body.scope,
                projects=body.projects,
                timeout_seconds=body.timeout_seconds,
                enabled=body.enabled,
                tool_policies=policies,
                is_mac=_is_mac_request(request),
            )
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        if tools._on_prune_tools is None:
            if reset_all:
                await _prune_allowed_tools(request, id, None)
            elif pruned:
                await _prune_allowed_tools(request, id, pruned)
        return view

    @app.delete("/api/tools/servers/{id}", dependencies=change)
    async def delete_server(id: str, request: Request) -> dict[str, bool]:
        tools = store(request)
        try:
            await tools.delete_server(id)
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        if tools._on_prune_tools is None:
            await _prune_allowed_tools(request, id, None)
        return {"deleted": True}

    @app.post("/api/tools/servers/{id}/stop", dependencies=[*guards, allow("answer")])
    async def stop_server(id: str, request: Request) -> dict[str, Any]:
        try:
            return await store(request).stop_server(id)
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/tools/servers/{id}/retry", dependencies=change)
    async def retry_server(id: str, request: Request) -> dict[str, Any]:
        try:
            return await store(request).retry_server(id)
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/tools/servers/{id}/secret", dependencies=change)
    async def set_server_secret(id: str, request: Request) -> JSONResponse:
        parsed = await _parse_secret_body(request, ServerSecretRequest)
        if isinstance(parsed, JSONResponse):
            return parsed
        try:
            result = await store(request).set_server_secret(
                id,
                header=parsed.header,
                value=parsed.value,
                env=parsed.env,
                is_mac=_is_mac_request(request),
            )
        except ToolsError as exc:
            return _no_store_error(exc.status_code, str(exc))
        return JSONResponse(status_code=200, content=result, headers=_NO_STORE)

    @app.post("/api/tools/servers/{id}/sign-in", dependencies=only_here)
    async def start_sign_in(id: str, request: Request) -> JSONResponse:
        try:
            result = await store(request).start_sign_in(id)
        except ToolsError as exc:
            return _no_store_error(exc.status_code, str(exc))
        return JSONResponse(status_code=200, content=result, headers=_NO_STORE)

    @app.delete("/api/tools/servers/{id}/sign-in", dependencies=only_here)
    async def cancel_sign_in(id: str, request: Request) -> dict[str, Any]:
        try:
            return await store(request).cancel_sign_in(id)
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.get("/api/tools/skills/{id}", dependencies=view)
    async def get_skill(
        id: str,
        request: Request,
        project: str | None = Query(default=None, max_length=4096),
    ) -> dict[str, Any]:
        checked = await _checked_project(request, project)
        known = [] if checked is not None else await _known_projects(request)
        try:
            return await store(request).skill_detail(id, project=checked, known_projects=known)
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.patch("/api/tools/skills/{id}", dependencies=change)
    async def patch_skill(
        id: str,
        body: SkillPatchRequest,
        request: Request,
        project: str | None = Query(default=None, max_length=4096),
    ) -> dict[str, Any]:
        checked = await _checked_project(request, project)
        known = [] if checked is not None else await _known_projects(request)
        try:
            return await store(request).update_skill(
                id,
                enabled=body.enabled,
                is_hidden=body.is_hidden,
                scope=body.scope,
                projects=body.projects,
                project=checked,
                known_projects=known,
            )
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/tools/skill-folders", dependencies=only_here)
    async def add_skill_folder(body: SkillFolderRequest, request: Request) -> dict[str, bool]:
        try:
            return store(request).add_skill_folder(body.path)
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.delete("/api/tools/skill-folders", dependencies=only_here)
    async def remove_skill_folder(body: SkillFolderRequest, request: Request) -> dict[str, bool]:
        try:
            return store(request).remove_skill_folder(body.path)
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/tools/skills/{id}/reveal", dependencies=only_here)
    async def reveal_skill(id: str, request: Request) -> dict[str, str]:
        known = await _known_projects(request)
        try:
            skill = await store(request).find_skill(id, known_projects=known)
        except ToolsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        if not await asyncio.to_thread(os.path.isdir, skill.path):
            raise HTTPException(status_code=404, detail="Skill folder not found.")  # words: draft
        if sys.platform != "darwin":
            await asyncio.to_thread(desktop.show_in_folder, skill.path)
            return {"status": "shown"}
        shown = await asyncio.create_subprocess_exec("/usr/bin/open", "-R", skill.path)
        await shown.wait()
        return {"status": "shown"}

    @app.post("/api/sessions/{session_id}/reset-care", dependencies=[*change, Depends(writable_session)], response_model=Work)
    async def reset_care(session: Session, request: Request) -> Work:
        await request.app.state.work.reset_care(session.id)
        work = (await as_it_is_now(session, request)).work
        assert work is not None
        return work
