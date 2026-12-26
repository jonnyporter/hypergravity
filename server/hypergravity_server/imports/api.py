"""HTTP routes for listing, scanning, continuing, and clearing imported conversations."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import words
from ..files.where import bring_keys
from ..git_run import GitProblem
from ..models import AgentID, SessionSummary
from ..rights import allow
from .store import (
    ImportFileMissing,
    ImportNotFound,
    ImportScanRunning,
    ImportStore,
    ImportWorkspaceError,
)

Guard = Callable[..., Any]
DefaultModelFn = Callable[[str, FastAPI], Awaitable[str]]
PresentSessionFn = Callable[[SessionSummary, Request], SessionSummary]


class ContinueImportRequest(BaseModel):
    agent_id: AgentID | None = None
    workspace_path: str | None = None
    own_copy: bool = False
    use_summary: bool = False


def register_import_routes(
    app: FastAPI,
    require_auth: Guard,
    require_this_mac: Guard,
    *,
    default_model_of: DefaultModelFn,
    as_it_is_now: PresentSessionFn,
) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    all_guards = [Depends(require_auth), allow("all")]
    mac_guards = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    @app.get("/api/imports", dependencies=look_guards)
    async def list_imports(
        request: Request,
        response: Response,
        q: str = Query(default="", max_length=500),
        source: str | None = Query(default=None, max_length=32),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        store: ImportStore = request.app.state.imports
        return await store.list_imports(q=q, source=source, offset=offset, limit=limit)

    @app.post("/api/imports/scan", dependencies=mac_guards)
    async def scan_imports(request: Request, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        store: ImportStore = request.app.state.imports
        try:
            return await store.scan()
        except ImportScanRunning as exc:
            raise HTTPException(status_code=409, detail=words.IMPORT_SCAN_RUNNING) from exc

    @app.post("/api/imports/{id}/continue", dependencies=all_guards)
    async def continue_import(
        id: str,
        request: Request,
        body: ContinueImportRequest | None = None,
    ) -> Any:
        store: ImportStore = request.app.state.imports
        opts = body or ContinueImportRequest()
        try:
            result = await store.continue_import(
                id,
                default_workspace=request.app.state.config.default_workspace,
                model_for_agent=lambda agent_id: default_model_of(agent_id, request.app),
                agent_id=opts.agent_id,
                workspace_path=opts.workspace_path,
                own_copy=opts.own_copy,
                use_summary=opts.use_summary,
                bring_keys_fn=bring_keys,
            )
        except ImportNotFound as exc:
            raise HTTPException(status_code=404, detail=words.IMPORT_NOT_FOUND) from exc
        except ImportFileMissing as exc:
            return JSONResponse(
                status_code=404,
                content={
                    "detail": words.IMPORT_FILE_MISSING,
                    "code": "source_file_missing",
                    "can_start_with_summary": exc.can_start_with_summary,
                },
            )
        except ImportWorkspaceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except GitProblem as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        if not result.already_existed:
            await request.app.state.work.created(result.session)
        return {
            "session": as_it_is_now(result.session, request).model_dump(),
            "already_existed": result.already_existed,
            "resume_kind": result.resume_kind,
            "imported_from": result.imported_from,
        }

    @app.delete("/api/imports/index", dependencies=mac_guards)
    async def clear_import_index(request: Request) -> dict[str, Any]:
        store: ImportStore = request.app.state.imports
        try:
            removed = await store.clear_index()
        except ImportScanRunning as exc:
            raise HTTPException(status_code=409, detail=words.IMPORT_SCAN_RUNNING) from exc
        return {"cleared": True, "removed": removed}
