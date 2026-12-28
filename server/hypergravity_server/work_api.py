"""The routes for the state of the work, and for what can be done with it."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from . import change_ranges, i18n, words
from .agents import LOCAL_AGENT
from .clients import is_this_mac
from .conversation import is_secret_path, normalize_comment_path
from .engine import EngineProblem
from .git_api import Session
from .work_multi_api import checked
from .work_multi_lander import Expected
from .git_run import GitProblem
from .git_work import project_of
from .groups import (
    CreateGroupRequest,
    GroupConflict,
    GroupNotFound,
    Groups,
    GroupSummary,
    ProposeGroupRequest,
    UpdateGroupRequest,
)
from .local_api import require_this_mac
from .models import AgentID, CommentSide, LineComment, SessionSummary, Work
from .races import (
    CreateRaceRequest,
    KeepRaceRequest,
    RaceComparison,
    RaceConflict,
    RaceNotFound,
    RemoveLoserRequest,
)
from .rights import DO_ANSWER_STEPS, allow, caller_rights, has_rights, require_rights, writable_session
from .work_checkpoints import (
    Checkpoint,
    CheckpointConflict,
    CheckpointList,
    CheckpointNotFound,
    CheckpointPreview,
    CheckpointRestore,
    PreviewCheckpointRequest,
    RestoreCheckpointRequest,
    SaveCheckpointRequest,
)
from .work_agreed import (
    AgreedAnswer,
    AgreedConflict,
    AgreedMissing,
    AgreedPatch,
    WorkAgreed,
    _fresh_values,
    _merge_net_values,
)
from .work_checks import CheckList, CheckProblem, WrittenCheck
from .work_clashes import ClashPlaces
from .work_keeper import WorkKeeper
from .work_landing import BatchConflict, BatchSessionSpec, MergeQueue
from .work_projects import (
    PieceInFull,
    Program,
    ProjectChange,
    ProjectForbidden,
    ProjectPicture,
    ProjectRow,
    Stopped,
    StopRequest,
)
from .work_asked import WorkAsked
from .work_review import (
    ReviewConflict,
    ReviewForbidden,
    ReviewMissing,
    WorkReviewer,
    set_fine,
    set_part_included,
    undo_part,
)
from .work import ChangeReview
from .work_steps import StepRefused, StepRequest, WorkSteps


class CheckRequest(BaseModel):
    repo: str | None = None
    # One of the list, or all that are chosen.
    check: str | None = Field(default=None, max_length=100)
    # Chooses these for the project, and no others, and runs them.
    trust: list[str | WrittenCheck] | None = Field(default=None, max_length=50)


class RepoChecks(CheckList):
    id: str
    name: str
    rel_path: str
    has_changes: bool


class CheckAnswer(CheckList):
    repos: list[RepoChecks] | None = None
    work: Work | None


class FixRequest(BaseModel):
    what: Literal["checks", "clash"]


class LandRequest(BaseModel):
    why: str | None = None
    repo_messages: dict[str, str] | None = None
    expected_tips: dict[str, Expected] | None = None
    # For the commit, if something is open. Otherwise it is the title.
    message: str | None = Field(default=None, max_length=20_000)


class CreateCommentRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    line: int | None = Field(default=None, ge=1)
    side: CommentSide = "new"
    excerpt: str = Field(default="", max_length=2000)
    body: str = Field(min_length=1, max_length=4000)

    @field_validator("path")
    @classmethod
    def _non_blank_path(cls, value: str) -> str:
        cleaned = normalize_comment_path(value)
        if not cleaned:
            raise ValueError("Path cannot be empty.")
        return cleaned

    @field_validator("body")
    @classmethod
    def _non_blank_body(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Comment cannot be empty.")
        return cleaned

    @field_validator("line", mode="before")
    @classmethod
    def _reject_bool_line(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("line must be an integer")
        return value


class UpdateCommentRequest(BaseModel):
    body: str = Field(min_length=1, max_length=4000)

    @field_validator("body")
    @classmethod
    def _non_blank_body(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Comment cannot be empty.")
        return cleaned


class UndoPartRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    part_id: str = Field(min_length=1, max_length=128)
    expected_hash: str | None = Field(default=None, max_length=128)


class IncludePartRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    part_id: str = Field(min_length=1, max_length=128)
    included: bool


class FineMarkRequest(BaseModel):
    scope: str = ""
    path: str = Field(min_length=1, max_length=4096)
    content_hash: str = Field(min_length=1, max_length=128)
    fine: bool


class MergeAllRequest(BaseModel, extra="forbid"):
    path: str = Field(min_length=1, max_length=4096)
    target: str = Field(min_length=1, max_length=1024)
    sessions: list[BatchSessionSpec]
    auto_resolve: bool = Field(default=True, strict=True)


class ReviewRequest(BaseModel):
    agent_id: AgentID | None = None


class AskedFine(BaseModel, extra="forbid"):
    point_id: str = Field(min_length=1, max_length=40)
    fine: bool = True


async def _checked_project(path: str, request: Request) -> str:
    folder = Path(path).expanduser()
    if not folder.is_absolute():
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
    is_remote = "phone" in request.scope or not is_this_mac(request.client.host if request.client else None)
    known: set[str] = set()
    if is_remote:
        state = request.app.state
        sessions = await state.db.list_sessions()
        known = {os.path.realpath(state.work.project_of(s)) for s in sessions}
        copies = {os.path.realpath(s.workspace_path) for s in sessions if s.is_in_copy}
        resolved = Path(os.path.realpath(folder))
        if not any(resolved.is_relative_to(Path(allowed)) for allowed in known | copies):
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
    if not folder.is_dir():
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
    root = await project_of(str(folder))
    if is_remote and os.path.realpath(root) not in known:
        raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
    return root


async def _folder(path: Annotated[str, Query(min_length=1, max_length=4096)], request: Request) -> str:
    return await _checked_project(path, request)


ProjectFolder = Annotated[str, Depends(_folder)]
RaceId = Annotated[str, PathParam(min_length=1, max_length=100)]
GroupId = Annotated[str, PathParam(min_length=1, max_length=100)]


async def as_it_is_now(session: SessionSummary, request: Request) -> SessionSummary:
    """With what is true at this moment, also when it was changed since."""
    state = request.app.state
    newest = await state.db.get_session(session.id) or session
    shown = state.work.with_work(state.agent.with_status(newest))
    if hasattr(state, "races"):
        shown = state.races.attach_work(shown)
    return state.groups.attach_work(shown) if hasattr(state, "groups") else shown


def register_work_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    orig_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def _review_lifespan(target: FastAPI) -> AsyncIterator[Any]:
        async with orig_lifespan(target) as state:
            if hasattr(target.state, "agent") and hasattr(target.state, "work"):
                await _reviewer_of_app(target).reconcile_startup()
                _asked_of_app(target)
            try:
                yield state
            finally:
                if hasattr(target.state, "asked_work"):
                    await target.state.asked_work.close()

    app.router.lifespan_context = _review_lifespan
    if not getattr(app.state, "_groups_lifespan_wrapped", False):
        original_lifespan = app.router.lifespan_context

        @asynccontextmanager
        async def _with_groups(target_app: FastAPI) -> AsyncIterator[Any]:
            async with original_lifespan(target_app) as state:
                groups = _ensure_groups(target_app)
                await groups.start()
                try:
                    yield state
                finally:
                    await groups.close()

        app.router.lifespan_context = _with_groups
        app.state._groups_lifespan_wrapped = True

    look_guards = [Depends(require_auth), allow("look")]
    answer_guards = [Depends(require_auth), allow("answer")]
    all_guards = [Depends(require_auth), allow("all")]
    mac_guards = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    @app.post("/api/sessions/{session_id}/seen", dependencies=[*look_guards, Depends(writable_session)])
    async def mark_seen(session: Session, request: Request, body: dict[str, list[str]] | None = None) -> SessionSummary:
        """A person has looked at the newest state, on any device."""
        keeper: WorkKeeper = request.app.state.work
        if body and "tests" in body:
            await keeper.saw_tests(session.id, body["tests"])
        else:
            await keeper.seen(session.id)
        return await as_it_is_now(session, request)

    @app.post("/api/sessions/{session_id}/do", dependencies=answer_guards, response_model=Work)
    async def do_step(session: Session, body: StepRequest, request: Request) -> Any:
        """One of the steps that are offered now. Otherwise nothing happens, and the answer has the
        state as it is."""
        if body.do not in DO_ANSWER_STEPS:
            require_rights(request, "all")
        steps: WorkSteps = request.app.state.steps
        problem: str | None = None
        codes: dict[str, str] = {}
        try:
            body._confirmed = getattr(request.state, "confirmed", {}).get(session.id)
            body._push = getattr(request.state, "push", {})
            await steps.do(session, body, rights=caller_rights(request))
        except StepRefused as exc:
            problem = str(exc)
            if exc.args and i18n.has_key(exc.args[0], "NOT_OFFERED"):
                codes["code"] = "not_offered"
        work = (await as_it_is_now(session, request)).work
        assert work is not None
        if problem is not None:
            return JSONResponse(status_code=409, content={"detail": problem, "work": work.model_dump(), **codes})
        return work

    @app.get("/api/sessions/{session_id}/agreed", dependencies=look_guards)
    async def get_agreed(session: Session, request: Request) -> AgreedAnswer:
        try:
            return await _agreed_of(request).get(session)
        except AgreedMissing as exc:
            raise HTTPException(status_code=404, detail="Session not found") from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail=words.NO_SUCH_FOLDER) from exc
        except (CheckProblem, EngineProblem, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.patch("/api/sessions/{session_id}/agreed", dependencies=[*all_guards, Depends(writable_session)], response_model=AgreedAnswer)
    async def patch_agreed(session: Session, body: AgreedPatch, request: Request) -> Any:
        try:
            return await _agreed_of(request).patch(session, body)
        except AgreedMissing as exc:
            raise HTTPException(status_code=404, detail="Session not found") from exc
        except AgreedConflict as exc:
            return JSONResponse(
                status_code=409,
                content={"detail": words.AGREED_CHANGED, "agreed": exc.current.model_dump()},
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail=words.NO_SUCH_FOLDER) from exc
        except (CheckProblem, EngineProblem, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/comments", dependencies=[*all_guards, Depends(writable_session)])
    async def create_comment(
        session: Session, body: CreateCommentRequest, request: Request
    ) -> LineComment:
        try:
            scrub = await _comment_scrubber(session, request)
        except GitProblem as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        is_secret = is_secret_path(body.path)
        clean_path = scrub(body.path)
        excerpt = "" if is_secret else scrub(body.excerpt)
        clean_body = scrub(body.body)
        try:
            return await request.app.state.db.add_line_comment(
                session.id,
                path=clean_path,
                line=body.line,
                side=body.side,
                excerpt=excerpt,
                body=clean_body,
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=404, detail="Session not found") from exc

    @app.patch("/api/sessions/{session_id}/comments/{cid}", dependencies=[*all_guards, Depends(writable_session)])
    async def update_comment(
        session: Session, cid: str, body: UpdateCommentRequest, request: Request
    ) -> LineComment:
        # Check the row before scanning secret files or touching `.git/info/exclude`.
        state = await request.app.state.db.get_line_comment_state(session.id, cid)
        if state == "not_found":
            raise HTTPException(status_code=404, detail="Comment not found")
        if state == "sent":
            raise HTTPException(status_code=409, detail=words.COMMENT_ALREADY_SENT)
        try:
            scrub = await _comment_scrubber(session, request)
        except GitProblem as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        status, updated = await request.app.state.db.update_line_comment(
            session.id, cid, scrub(body.body)
        )
        if status == "not_found":
            raise HTTPException(status_code=404, detail="Comment not found")
        if status == "sent":
            raise HTTPException(status_code=409, detail=words.COMMENT_ALREADY_SENT)
        assert updated is not None
        return updated

    @app.delete("/api/sessions/{session_id}/comments/{cid}", dependencies=[*all_guards, Depends(writable_session)])
    async def delete_comment(
        session: Session, cid: str, request: Request
    ) -> dict[str, bool]:
        status = await request.app.state.db.delete_line_comment(session.id, cid)
        if status == "not_found":
            raise HTTPException(status_code=404, detail="Comment not found")
        if status == "sent":
            raise HTTPException(status_code=409, detail=words.COMMENT_ALREADY_SENT)
        return {"deleted": True}

    @app.post("/api/sessions/{session_id}/parts/undo", dependencies=[*all_guards, Depends(writable_session)])
    async def undo_session_part(
        session: Session, body: UndoPartRequest, request: Request
    ) -> dict[str, Any]:
        try:
            return await undo_part(
                session,
                path=body.path,
                part_id=body.part_id,
                expected_hash=body.expected_hash,
                agent=request.app.state.agent,
                keeper=request.app.state.work,
            )
        except ReviewForbidden as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ReviewConflict, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.patch("/api/sessions/{session_id}/parts/include", dependencies=[*all_guards, Depends(writable_session)])
    async def include_session_part(
        session: Session, body: IncludePartRequest, request: Request
    ) -> dict[str, Any]:
        try:
            return await set_part_included(
                session,
                path=body.path,
                part_id=body.part_id,
                included=body.included,
                keeper=request.app.state.work,
            )
        except ReviewForbidden as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ReviewConflict, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.put("/api/sessions/{session_id}/fine", dependencies=[*all_guards, Depends(writable_session)])
    async def put_session_fine(
        session: Session, body: FineMarkRequest, request: Request
    ) -> dict[str, Any]:
        try:
            if body.scope:
                keeper = request.app.state.work
                compared = await change_ranges.ranges(session, keeper, request.app.state.db, body.scope)
                record = keeper.record_of(session.id)
                if not record or not any(f["path"] == body.path and f["content_hash"] == body.content_hash
                                         for f in compared.get("files", [])):
                    raise ReviewConflict(words.NOT_FINE_CHANGED)
                key = body.scope + "\0" + body.path
                if body.fine:
                    record.fine_marks[key] = body.content_hash
                else:
                    record.fine_marks.pop(key, None)
                await keeper.save(session.id)
                return {"path": body.path, "is_fine": body.fine, "content_hash": body.content_hash}
            return await set_fine(
                session,
                path=body.path,
                content_hash=body.content_hash,
                fine=body.fine,
                keeper=request.app.state.work,
            )
        except ReviewForbidden as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ReviewConflict, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/review", dependencies=[*all_guards, Depends(writable_session)], status_code=202)
    async def start_session_review(
        session: Session, request: Request, body: ReviewRequest | None = None
    ) -> ChangeReview:
        try:
            return await _reviewer_of(request).start(
                session, agent_id=body.agent_id if body is not None else None
            )
        except ReviewMissing as exc:
            raise HTTPException(status_code=404, detail="Session not found") from exc
        except ReviewForbidden as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ReviewConflict, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.delete("/api/sessions/{session_id}/review", dependencies=[*answer_guards, Depends(writable_session)])
    async def cancel_session_review(
        session: Session, request: Request
    ) -> ChangeReview:
        try:
            return await _reviewer_of(request).cancel(session)
        except ReviewMissing as exc:
            raise HTTPException(status_code=404, detail="Session not found") from exc
        except (ReviewConflict, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/sessions/{session_id}/asked", dependencies=look_guards)
    async def get_asked(session: Session, request: Request) -> dict[str, Any]:
        """Whether the work has what the person asked for, and who would read it."""
        async def nothing(_: WorkAsked) -> None:
            return None
        return await _asked(request, session, nothing)

    @app.post("/api/sessions/{session_id}/asked", dependencies=[*all_guards, Depends(writable_session)], status_code=202)
    async def check_asked(session: Session, request: Request) -> dict[str, Any]:
        return await _asked(request, session, lambda asked: asked.start(session))

    @app.delete("/api/sessions/{session_id}/asked", dependencies=[*answer_guards, Depends(writable_session)])
    async def stop_asked(session: Session, request: Request) -> dict[str, Any]:
        return await _asked(request, session, lambda asked: asked.cancel(session))

    @app.post("/api/sessions/{session_id}/asked/fine", dependencies=[*all_guards, Depends(writable_session)])
    async def set_asked_fine(session: Session, request: Request, body: AskedFine) -> dict[str, Any]:
        """One point is fine as it is."""
        return await _asked(request, session, lambda asked: asked.set_aside(session, body.point_id, body.fine))

    @app.get("/api/sessions/{session_id}/checks", dependencies=look_guards)
    async def get_checks(session: Session, request: Request) -> CheckAnswer:
        """What can be run in its project, how it stands, and what counts."""
        return await _checks(session, request)

    @app.post("/api/sessions/{session_id}/checks", dependencies=[*all_guards, Depends(writable_session)])
    async def run_checks(session: Session, body: CheckRequest, request: Request) -> CheckAnswer:
        checker = request.app.state.work.checker
        try:
            keeper = request.app.state.work
            if (record := keeper.record_of(session.id)) and len(record.repos) >= 2:
                if body.trust is not None:
                    selected = next((r for r in record.repos if r.id == body.repo and r.folder and not r.read_only), None)
                    if not selected:
                        raise CheckProblem(words.NOT_OFFERED)
                    await checker.choose_in(selected.path, selected.folder, body.trust)
                if body.trust is None or body.trust:
                    await checker.start_multi(session, body.repo, body.check)
            elif body.trust is None:
                await checker.start(session, body.check)
            elif await checker.choose(session, body.trust) and not request.app.state.agent.is_running(session.id):
                checker.drop(session.id)
                await checker.start(session)
        except CheckProblem as exc:
            if exc.args and i18n.has_key(exc.args[0], "CHECKS_ARE_RUNNING"):
                raise HTTPException(409, exc.args[0]) from exc
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return await _checks(session, request)

    @app.delete("/api/sessions/{session_id}/checks", dependencies=[*answer_guards, Depends(writable_session)])
    async def stop_checks(session: Session, request: Request) -> CheckAnswer:
        await request.app.state.work.checker.stop(session.id)
        return await _checks(session, request)

    @app.get("/api/sessions/{session_id}/clash", dependencies=look_guards)
    async def get_clash(
        session: Session, request: Request, other: Annotated[str | None, Query(alias="with", max_length=100)] = None,
        repo: str | None = None,
    ) -> ClashPlaces:
        """Both sides of every place, with another session, or with main."""
        try:
            return await request.app.state.work.clashes.places(session, other, repo=repo)
        except GitProblem as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/fix", dependencies=all_guards)
    async def fix(session: Session, body: FixRequest, request: Request) -> Any:
        """Gives what is wrong to the agent, as the step of the same name does."""
        return await do_step(session, StepRequest(do=f"fix_{body.what}"), request)

    @app.post("/api/sessions/{session_id}/land", dependencies=all_guards, response_model=Work)
    async def land(session: Session, body: LandRequest, request: Request) -> Any:
        """Sends it on its way into main. How far it is stands in `landing`."""
        keeper: WorkKeeper = request.app.state.work
        if (record := keeper.record_of(session.id)) and len(record.repos) >= 2:
            async with request.app.state.steps.lock_for(session.id):
                if keeper.move_lock_reason(session.id) or body.why and keeper.work_for(session).why != body.why:
                    raise HTTPException(409, words.NOT_OFFERED)
                failure = await checked(keeper, session, keeper.multi.start(
                    session, body.expected_tips or {}, body.repo_messages or {},
                    reviewed=getattr(request.state, "reviewed_tests", {}).get(session.id),
                ))
                return failure or keeper.work_for(session)
        if body.expected_tips or body.repo_messages:
            raise HTTPException(409, words.NOT_OFFERED)
        return await do_step(session, StepRequest(do="land", message=body.message), request)

    @app.delete("/api/sessions/{session_id}/land", dependencies=[*answer_guards, Depends(writable_session)])
    async def do_not_land(session: Session, request: Request) -> Work | None:
        request.app.state.work.multi.cancel(session.id)
        await request.app.state.work.lander.stop(session.id)
        return (await as_it_is_now(session, request)).work

    @app.post("/api/sessions/{session_id}/clean-up", dependencies=all_guards, response_model=Work)
    async def clean_up(session: Session, request: Request) -> Any:
        groups = await _groups_of(request)
        if groups.blocks_session(session.id):
            work = (await as_it_is_now(session, request)).work
            assert work is not None
            return JSONResponse(
                status_code=409,
                content={"detail": words.GROUP_PART_STILL_IN_GROUP, "work": work.model_dump()},
            )
        return await do_step(session, StepRequest(do="clean_up"), request)

    async def tried[T](answer: Coroutine[Any, Any, T]) -> T:
        try:
            return await answer
        except CheckpointNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ProjectForbidden as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (CheckProblem, CheckpointConflict, EngineProblem, GitProblem) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/projects", dependencies=look_guards)
    async def list_projects(request: Request) -> dict[str, list[ProjectRow]]:
        return {"projects": await request.app.state.work.projects.listed()}

    @app.get("/api/project", dependencies=look_guards)
    async def get_project(path: ProjectFolder, request: Request) -> ProjectPicture:
        """Everything in one of them. With `is_looking` there is more to see in a moment."""
        return await tried(request.app.state.work.projects.picture(path))

    @app.patch("/api/project", dependencies=all_guards)
    async def change_project(
        path: Annotated[str, Query(min_length=1, max_length=4096)], body: ProjectChange, request: Request,
    ) -> ProjectPicture:
        try:
            path = await _checked_project(path, request)
        except HTTPException as exc:
            if exc.status_code != 404 or body.model_fields_set != {"archived"} or body.archived is None:
                raise
            picture = await request.app.state.work.projects.archive_missing(path, body.archived)
            if picture is None:
                raise
            return picture
        mac_fields = {"repos", "auto_trash_hours", "strip_agent_names", "revoke_hooks"}
        mac_fields.update({"tracker_url", "host_url", "tracker_account", "host_account", "host_kind", "tracker_kind"})
        if body.model_fields_set & mac_fields:
            await require_this_mac(request)
        return await tried(request.app.state.work.projects.change(path, body))

    @app.get("/api/project/merge-all", dependencies=look_guards)
    async def merge_queue(path: ProjectFolder, request: Request, target: str | None = None) -> MergeQueue:
        return await tried(request.app.state.work.lander.queue_picture(path, target=target))

    @app.post("/api/project/merge-all", dependencies=all_guards)
    async def merge_all(body: MergeAllRequest, request: Request) -> Any:
        project = await _checked_project(body.path, request)
        lander = request.app.state.work.lander
        try:
            return await lander.start_batch(project, body.target, body.sessions, auto_resolve=body.auto_resolve,
                                            reviewed=getattr(request.state, "reviewed_tests", None))
        except BatchConflict as exc:
            return JSONResponse(status_code=409, content={
                "detail": str(exc), "eligible": [row.model_dump() for row in exc.eligible], "reasons": exc.reasons,
            })
        except GitProblem as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.delete("/api/project/merge-all", dependencies=answer_guards)
    async def cancel_batch(
        path: ProjectFolder, batch_id: Annotated[str, Query(min_length=1, max_length=100)], request: Request
    ) -> dict[str, list[str]]:
        return await tried(request.app.state.work.lander.cancel_batch(path, batch_id))

    @app.get("/api/project/piece", dependencies=look_guards)
    async def get_piece(path: ProjectFolder, id: Annotated[str, Query(max_length=4096)], request: Request) -> PieceInFull:
        return await tried(request.app.state.work.projects.piece(path, id))

    @app.post("/api/project/init", dependencies=mac_guards)
    async def init_project(path: ProjectFolder, request: Request) -> ProjectPicture:
        return await tried(request.app.state.work.projects.init(path))

    @app.get("/api/project/checkpoints", dependencies=look_guards)
    async def list_checkpoints(path: ProjectFolder, request: Request) -> CheckpointList:
        return await tried(request.app.state.work.checkpoints.listed(path))

    @app.post("/api/project/checkpoints", dependencies=all_guards)
    async def save_checkpoint(path: ProjectFolder, body: SaveCheckpointRequest, request: Request) -> Checkpoint:
        return await tried(request.app.state.work.checkpoints.save(path, body.label, body.ignored))

    @app.post("/api/project/checkpoints/{id}/preview", dependencies=look_guards)
    async def preview_checkpoint(
        id: Annotated[str, PathParam(min_length=1, max_length=120)],
        path: ProjectFolder,
        body: PreviewCheckpointRequest,
        request: Request,
    ) -> CheckpointPreview:
        return await tried(request.app.state.work.checkpoints.preview(path, id, body.files))

    @app.post("/api/project/checkpoints/{id}/restore", dependencies=all_guards)
    async def restore_checkpoint(
        id: Annotated[str, PathParam(min_length=1, max_length=120)],
        path: ProjectFolder,
        body: RestoreCheckpointRequest,
        request: Request,
    ) -> CheckpointRestore:
        async def restore() -> CheckpointRestore:
            try:
                return await request.app.state.work.checkpoints.restore(
                    path, id, body.files, is_undo=body.is_undo,
                    expected_tree=getattr(request.state, "checkpoint_tree", None),
                    review_again=lambda: request.app.state.sure.guard(request, again=True),
                )
            except EngineProblem as exc:
                if exc.why == "tree_changed":
                    # The code was consumed before entering the project lock. Offer fresh facts.
                    await request.app.state.sure.guard(request)
                raise

        return await tried(restore())

    @app.get("/api/running", dependencies=look_guards)
    async def get_running(request: Request) -> dict[str, list[Program]]:
        return {"programs": await tried(request.app.state.work.projects.running_strict())}

    @app.post("/api/running/stop", dependencies=all_guards)
    async def stop_program(body: StopRequest, request: Request) -> Stopped:
        return await tried(request.app.state.work.projects.stop(body))

    @app.post("/api/races", dependencies=all_guards, response_model=RaceComparison)
    async def create_race(body: CreateRaceRequest, request: Request) -> RaceComparison:
        project = await _checked_project(body.project, request)
        try:
            return await request.app.state.races.create(body, project=project)
        except RaceConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/races/{race_id}", dependencies=look_guards, response_model=RaceComparison)
    async def get_race(race_id: RaceId, request: Request) -> RaceComparison:
        try:
            return await request.app.state.races.get(race_id)
        except RaceNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/races/{race_id}/keep", dependencies=all_guards, response_model=RaceComparison)
    async def keep_race(race_id: RaceId, body: KeepRaceRequest, request: Request) -> RaceComparison:
        try:
            return await request.app.state.races.keep(race_id, body.session_id)
        except RaceNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RaceConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/races/{race_id}/remove-loser", dependencies=all_guards, response_model=RaceComparison)
    async def remove_race_loser(race_id: RaceId, body: RemoveLoserRequest, request: Request) -> RaceComparison:
        try:
            return await request.app.state.races.remove_loser(
                race_id, confirm=body.confirm, session_id=body.session_id
            )
        except RaceNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RaceConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/groups/propose", dependencies=look_guards, response_model=GroupSummary)
    async def propose_group(body: ProposeGroupRequest, request: Request) -> GroupSummary:
        source_session: SessionSummary | None = None
        if body.session_id is not None:
            source_session = await request.app.state.db.get_session(body.session_id)
            if source_session is None:
                raise HTTPException(status_code=404, detail="Session not found")
        raw_project = body.project or (
            request.app.state.work.project_of(source_session) if source_session is not None else None
        )
        if not raw_project:
            raise HTTPException(status_code=409, detail=words.GROUP_NEED_SOURCE)
        project = await _checked_project(raw_project, request)
        groups = await _groups_of(request)
        try:
            return await groups.propose(
                body, project=project, source_session=source_session,
                save=has_rights(caller_rights(request), "all"),
            )
        except GroupConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/groups", dependencies=all_guards, response_model=GroupSummary)
    async def create_group(body: CreateGroupRequest, request: Request) -> GroupSummary:
        project = await _checked_project(body.project, request)
        groups = await _groups_of(request)
        try:
            return await groups.create(body, project=project)
        except GroupConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/groups", dependencies=look_guards)
    async def list_groups(
        request: Request,
        project: Annotated[str | None, Query(max_length=4096)] = None,
    ) -> dict[str, list[GroupSummary]]:
        checked = await _checked_project(project, request) if project else None
        groups = await _groups_of(request)
        return {"groups": await groups.list(project=checked)}

    @app.get("/api/groups/{group_id}", dependencies=look_guards, response_model=GroupSummary)
    async def get_group(group_id: GroupId, request: Request) -> GroupSummary:
        groups = await _groups_of(request)
        try:
            return await groups.get(group_id)
        except GroupNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.patch("/api/groups/{group_id}", dependencies=all_guards, response_model=GroupSummary)
    async def update_group(group_id: GroupId, body: UpdateGroupRequest, request: Request) -> GroupSummary:
        groups = await _groups_of(request)
        try:
            return await groups.update(group_id, body)
        except GroupNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GroupConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/groups/{group_id}/start", dependencies=all_guards, response_model=GroupSummary)
    async def start_group(group_id: GroupId, request: Request) -> GroupSummary:
        groups = await _groups_of(request)
        try:
            return await groups.start_group(group_id)
        except GroupNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GroupConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/groups/{group_id}/land", dependencies=all_guards, response_model=GroupSummary)
    async def land_group(group_id: GroupId, request: Request) -> GroupSummary:
        groups = await _groups_of(request)
        try:
            return await groups.land(group_id, reviewed=getattr(request.state, "group_tests", None))
        except GroupNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GroupConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _default_model_of(agent_id: str, app: FastAPI) -> str:
    if agent_id != LOCAL_AGENT:
        return "default"
    return await app.state.lmstudio.default_model(app.state.config.default_model)


def _ensure_groups(app: FastAPI) -> Groups:
    state = app.state
    groups: Groups | None = getattr(state, "groups", None)
    if groups is None:
        events = getattr(state, "events", None)
        steps = getattr(state, "steps", None)
        groups = Groups(
            state.agent,
            state.work,
            lambda agent_id: _default_model_of(agent_id, app),
            worker_settings_of=lambda: state.config.workers,
            on_event=events.group_updated if events is not None else None,
            session_lock=steps.lock_for if steps is not None else None,
        )
        groups.attach_keeper(state.work)
        state.groups = groups
    return groups


async def _groups_of(request: Request) -> Groups:
    groups = _ensure_groups(request.app)
    if not groups.is_loaded:
        await groups.start()
    return groups


def _agreed_of(request: Request) -> WorkAgreed:
    state = request.app.state
    agreed: WorkAgreed | None = getattr(state, "agreed", None)
    if agreed is None:
        agreed = WorkAgreed(state.agent, state.projects, state.work)
        state.agreed = agreed
    return agreed


def _reviewer_of_app(app: FastAPI) -> WorkReviewer:
    state = app.state
    reviewer: WorkReviewer | None = getattr(state, "reviewer", None)
    if reviewer is None:
        reviewer = WorkReviewer(state.agent, state.work)
        state.reviewer = reviewer
    return reviewer


def _reviewer_of(request: Request) -> WorkReviewer:
    return _reviewer_of_app(request.app)


def _asked_of_app(app: FastAPI) -> WorkAsked:
    state = app.state
    asked: WorkAsked | None = getattr(state, "asked_work", None)
    if asked is None:
        asked = WorkAsked(state.agent, state.work, _reviewer_of_app(app), lambda: state.config.check_finished_work)
        state.asked_work = asked
    return asked


async def _asked(request: Request, session: SessionSummary, do: Callable[[WorkAsked], Any]) -> dict[str, Any]:
    asked = _asked_of_app(request.app)
    try:
        await do(asked)
        return await asked.answer(session)
    except ReviewMissing as exc:
        raise HTTPException(status_code=404, detail="Not found") from exc
    except (ReviewConflict, GitProblem) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _comment_scrubber(
    session: SessionSummary, request: Request
) -> Callable[[str], str]:
    agent = request.app.state.agent
    db = request.app.state.db
    record = request.app.state.work.record_of(session.id)
    candidates = (session.workspace_path, session.copy_of, record.project if record else None)
    folders = tuple(
        dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder))
    )
    if not agent.nets.knows(session.id) and folders:
        try:
            await agent.nets.begin(session.id, *folders)
        except Exception:
            if await db.get_session(session.id) is None:
                agent.nets.forget(session.id)
            raise
        if await db.get_session(session.id) is None:
            agent.nets.forget(session.id)
            raise HTTPException(status_code=404, detail="Session not found")
    try:
        merged = await _fresh_values(folders)
    except Exception:
        if await db.get_session(session.id) is None:
            agent.nets.forget(session.id)
        raise
    _merge_net_values(merged, agent.nets, session.id)
    if await db.get_session(session.id) is None:
        agent.nets.forget(session.id)
        raise HTTPException(status_code=404, detail="Session not found")

    def scrub(text: str) -> str:
        return agent.nets.out_of(session.id, merged.out_of(text))

    return scrub


async def _checks(session: SessionSummary, request: Request) -> CheckAnswer:
    try:
        keeper = request.app.state.work
        if (record := keeper.record_of(session.id)) and len(record.repos) >= 2:
            await keeper.refresh_repos(session.id, record)
            repos = []
            for r in record.repos:
                listed = CheckList(checks=[], by_itself=False)
                if record.is_copy and r.folder and not r.read_only and r.kind != "plain":
                    listed = await keeper.checker.listed_repo(session.id, r)
                repos.append(RepoChecks(**listed.model_dump(), id=r.id, name=r.name, rel_path=r.rel_path,
                                        has_changes=bool(r.facts and (r.facts.files or r.facts.commits))))
            return CheckAnswer(checks=[], by_itself=False, repos=repos, work=keeper.work_for(session))
        listed = await keeper.checker.listed(session)
    except CheckProblem as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return CheckAnswer(**listed.model_dump(), work=(await as_it_is_now(session, request)).work)
