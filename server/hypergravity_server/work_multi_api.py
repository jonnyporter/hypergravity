"""Session copies and explicit actions that need an exact set of repository heads."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool

from . import words
from .engine import EngineProblem
from .git_api import Session
from .git_run import GitProblem
from .models import SessionSummary
from .rights import allow, writable_session
from .tools import get_workspace_git_changes
from .work import WorkRecord
from .work_multi_lander import writable
from .work_multi_requests import OpenAll, PushAll, WorkMultiRequests

if TYPE_CHECKING:
    from .work_keeper import WorkKeeper


class Undo(BaseModel, extra="forbid"):
    landing_id: str
    expected_tips: dict[str, str]
    only_safe: StrictBool = False


async def changes(keeper: WorkKeeper, session: SessionSummary, record: WorkRecord, ignore_space: bool) -> dict[str, Any]:
    await keeper.refresh_repos(session.id, record)
    scrub = await keeper.requests._project_scrubber(
        session.id, record.project, *(p for r in record.repos for p in (r.path, r.folder))
    )
    if scrub is None:
        raise HTTPException(409, words.COULD_NOT_LOOK)
    work = keeper.work_for(session)
    facts = {repo.id: repo for repo in work.repos or []}
    files, groups = [], []
    for r in record.repos:
        state = facts[r.id].model_dump()
        changed = []
        if record.is_copy and r.folder and not r.read_only and r.kind != "plain":
            changed = (await get_workspace_git_changes(r.folder, ignore_space=ignore_space))["files"]
            for file in changed:
                file["diff"] = keeper._scrub_text(session.id, scrub(file["diff"]))
        groups.append({**state, "files": changed, "default_message": scrub(session.title),
                       "branch": r.facts.branch if r.facts else None, "target": r.target, "is_git_repo": r.kind != "plain"})
        files.extend({**f, "path": f"{r.rel_path}/{f['path']}" if r.rel_path != "." else f["path"]} for f in changed)
    return {"repos": groups, "files": files, "is_git_repo": bool(writable(record))}


async def checked(
    keeper: WorkKeeper, session: SessionSummary, operation: Coroutine[Any, Any, Any]
) -> Any:
    try:
        return await operation
    except (GitProblem, EngineProblem, OSError) as exc:
        if (record := keeper.record_of(session.id)) and len(record.repos) >= 2:
            await keeper.refresh_repos(session.id, record)
        detail = keeper._scrub_text(session.id, str(exc)) if isinstance(exc, GitProblem) else words.COULD_NOT_LOOK
        return JSONResponse(status_code=409, content={"detail": detail, "work": keeper.work_for(session).model_dump()})


def register_multi_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    guards = [Depends(require_auth), allow("all"), Depends(writable_session)]

    @app.post("/api/sessions/{session_id}/push-all", dependencies=guards)
    async def push_all(session: Session, body: PushAll, request: Request) -> Any:
        keeper = request.app.state.work
        return await checked(keeper, session, WorkMultiRequests(keeper).send(session, body))

    @app.post("/api/sessions/{session_id}/pull-requests", dependencies=guards)
    async def open_all(session: Session, body: OpenAll, request: Request) -> Any:
        keeper = request.app.state.work
        return await checked(keeper, session, WorkMultiRequests(keeper).send(session, body))

    @app.post("/api/sessions/{session_id}/undo-merge", dependencies=guards)
    async def undo_merge(session: Session, body: Undo, request: Request) -> Any:
        keeper = request.app.state.work
        record = keeper.record_of(session.id)
        if record and len(record.repos) < 2:
            failure = await checked(keeper, session, keeper.lander.undo(
                session, body.landing_id, body.expected_tips, body.only_safe
            ))
            if failure is not None:
                return failure
            return {"reverted": list(body.expected_tips), "phase": "rolled_back",
                    "work": keeper.work_for(session), "skipped": {}}
        failure = await checked(keeper, session, keeper.multi.undo(
            session, body.landing_id, body.expected_tips, body.only_safe
        ))
        if failure is not None:
            return failure
        latest = keeper.multi.latest[session.id]
        record = keeper.records[session.id]
        await keeper.refresh_repos(session.id, record)
        result = {
            "reverted": latest.reverted_repos, "phase": latest.phase, "work": keeper.work_for(session).model_dump(),
            "skipped": {k: v for k, v in latest.states.items() if v != "not_merged"},
        }
        if latest.applied_repos:
            names = [r.name for r in record.repos if r.id in latest.applied_repos]
            detail = keeper._scrub_text(session.id, words.multi_undo_incomplete(names))
            return JSONResponse(status_code=409, content={"detail": detail, **result})
        return result
