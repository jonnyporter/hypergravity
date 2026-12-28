"""What the apps and `hyg` can ask for about the work in a session's folder."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from collections.abc import Callable, Coroutine
from contextlib import nullcontext
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request

from pydantic import BaseModel

from . import git_merge, git_run, git_multi, git_work, words
from .git_work import GitProblem, GitState, PullRequest, Restore
from .models import (
    BranchRequest,
    CommitRequest,
    PullRequestRequest,
    RestoreRequest,
    SessionSummary,
)
from .rights import allow
from .sure import recheck
from .work import SingleLanding
from .work_review import part_keys_for_excluded, shift_excluded_after_commit

logger = logging.getLogger(__name__)
_RECORD_TIMEOUT_SECONDS = 8.0


async def _found(session_id: str, request: Request) -> SessionSummary:
    session = await request.app.state.db.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


Session = Annotated[SessionSummary, Depends(_found)]


def _ensure_writable(session: SessionSummary, request: Request) -> None:
    checker = getattr(request.app.state.work, "move_lock_reason", None)
    reason = checker(session.id) if callable(checker) else None
    if reason:
        raise HTTPException(status_code=409, detail=reason)


def _session_lock(request: Request, session_id: str) -> Any:
    steps = getattr(request.app.state, "steps", None)
    lock_for = getattr(steps, "lock_for", None)
    return lock_for(session_id) if callable(lock_for) else nullcontext()


class Incoming(BaseModel):
    branch: str
    before: str
    tip: str
    count: int


async def _incoming(session: SessionSummary, request: Request) -> Incoming:
    keeper = request.app.state.work
    record = keeper.record_of(session.id)
    if not session.is_in_copy or not session.copy_of or not record or not record.target or len(record.repos) >= 2:
        raise HTTPException(409, words.NOT_OFFERED)
    folder, branch = session.workspace_path, record.target
    if keeper._chosen.of(record.project or session.copy_of).fetch_before_merge:
        tip = await git_work.fresh_base(folder, branch)
    else:
        tip = await git_work.tip_of(folder, "refs/heads/" + branch)
    before = await git_work.tip_of(folder, "HEAD")
    if not tip or not before:
        raise HTTPException(409, words.COULD_NOT_LOOK)
    count = await git_run.do(folder, "rev-list", "--count", f"{before}..{tip}")
    return Incoming(branch=branch, before=before, tip=tip, count=int(count))


def register_git_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    all_guards = [Depends(require_auth), allow("all")]

    async def tried[T](work: Coroutine[Any, Any, T]) -> T:
        try:
            return await work
        except GitProblem as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail="This folder no longer exists.") from exc

    @app.get("/api/sessions/{session_id}/git", dependencies=look_guards)
    async def get_git(session: Session, request: Request, pull_request: bool = False) -> GitState:
        if not await asyncio.to_thread(os.path.isdir, session.workspace_path):
            raise HTTPException(404, words.NO_SUCH_FOLDER)
        keeper = request.app.state.work
        cfg = keeper._chosen.of(keeper.project_of(session))
        url, account = cfg.bitbucket_binding()
        return await tried(
            git_work.state_of(
                session.workspace_path, with_pull_request=pull_request,
                host_kind=cfg.host_kind, host_url=url, host_account=account,
                copy_of=session.copy_of if session.is_in_copy else None
            )
        )

    @app.get("/api/sessions/{session_id}/git/incoming", dependencies=all_guards)
    async def incoming(session: Session, request: Request) -> Incoming:
        return await tried(_incoming(session, request))

    @app.post("/api/sessions/{session_id}/git/incoming", dependencies=all_guards)
    async def take_in(session: Session, body: Incoming, request: Request) -> dict[str, Any]:
        keeper = request.app.state.work
        async with _session_lock(request, session.id):
            session = await _found(session.id, request)
            _ensure_writable(session, request)
            if session.is_active or not session.copy_of or body.count < 1:
                raise HTTPException(409, words.NOT_OFFERED)
            async with keeper.lander._turn_lock(session.copy_of):
                if await tried(_incoming(session, request)) != body:
                    raise HTTPException(409, words.SURE_MOVED)
                opts = await tried(keeper.git_options(session.id, session.copy_of, git_work.MERGE_HOOKS))
                await recheck(request)
                await tried(git_merge.take_in(session.workspace_path, body.branch, incoming=body.tip,
                                              expected=body.before, **opts))
            await keeper.look(session.id)
            return {"work": keeper.work_for(session)}

    @app.post("/api/sessions/{session_id}/git/commit", dependencies=all_guards)
    async def commit(session: Session, body: CommitRequest, request: Request) -> dict[str, Any]:
        _ensure_writable(session, request)
        async with _session_lock(request, session.id):
            _ensure_writable(session, request)
            await recheck(request)
            keeper = request.app.state.work
            record = keeper.record_of(session.id)
            if record and len(record.repos) >= 2:
                if (not record.is_copy or not body.repo_commits or body.push or body.message or any(record.excluded_parts.values())
                        or session.id in keeper.multi.tasks or request.app.state.agent.is_running(session.id)):
                    raise HTTPException(409, words.NOT_OFFERED)
                selected = {row.repo_id: row.message for row in body.repo_commits}
                repos = {r.id: r for r in record.repos if r.folder and not r.read_only and r.kind != "plain"}
                scrub = await keeper.requests._project_scrubber(
                    session.id, record.project, *(p for r in record.repos for p in (r.folder, r.path))
                )
                if (not scrub or any(scrub(m) != m for m in selected.values())
                        or len(selected) != len(body.repo_commits) or not selected.keys() <= repos.keys()):
                    raise HTTPException(409, words.NOT_OFFERED)
                hooks = {}
                for rid in selected:
                    opts = await tried(keeper.git_options(session.id, repos[rid].folder, git_work.COMMIT_HOOKS))
                    hooks[rid] = opts.get("approved_hooks", {})
                # Check every reviewed copy before the first commit, including edits made during confirmation.
                if any(row.expected_tip or row.expected_tree for row in body.repo_commits):
                    await keeper.refresh_repos(session.id, record)
                    for row in body.repo_commits:
                        facts = repos[row.repo_id].facts
                        if (not facts or not row.expected_tip or not row.expected_tree
                                or (row.expected_tip, row.expected_tree) != (facts.tip, facts.tree)):
                            raise HTTPException(409, words.NOT_OFFERED)
                result = await tried(git_multi.commit_multi(
                    record.repos, selected, approved_hooks_by_repo=hooks,
                    strip_agent_names=keeper._chosen.of(keeper.project_of(session)).strip_agent_names,
                ))
                await keeper.refresh_repos(session.id, record)
                return {"commits": result.commits,
                        "failed": {k: keeper._scrub_text(session.id, v) for k, v in result.failed.items()}}
            if body.repo_commits is not None or not body.message:
                raise HTTPException(409, words.NOT_OFFERED)
            only = None if session.is_in_copy else keeper.own_files(session.id)
            excluded_parts = (
                {path: list(ids) for path, ids in record.excluded_parts.items() if ids}
                if record is not None
                else {}
            )
            before_keys = await part_keys_for_excluded(session.workspace_path, excluded_parts, only=only)
            opts = await tried(keeper.git_options(session.id, session.workspace_path, git_work.COMMIT_HOOKS))
            if keeper._chosen.of(keeper.project_of(session)).strip_agent_names:
                opts["strip_agent_names"] = True
            name = await tried(
                git_work.commit(
                    session.workspace_path, body.message, only=only, excluded_parts=excluded_parts or None, **opts
                )
            )
            await keeper.committed(session, name)
            await shift_excluded_after_commit(
                session.id,
                workspace_path=session.workspace_path,
                before_keys=before_keys,
                committed_excluded=excluded_parts,
                keeper=keeper,
            )
            keeper.look_soon(session.id)
            pushed: str | None = None
            if body.push:
                try:
                    opts = await keeper.git_options(session.id, session.workspace_path, git_work.PUSH_HOOKS)
                    if chosen := getattr(request.state, "push", None):
                        opts.update(chosen, expected_tip=name)
                    pushed = await git_work.push(session.workspace_path, **opts)
                except GitProblem as exc:
                    # The first half is done, and nobody should do it again.
                    raise HTTPException(
                        status_code=409, detail=f"Committed as {name}, not pushed. {exc}"
                    ) from exc
            return {"commit": name, "pushed": pushed}

    @app.post("/api/sessions/{session_id}/git/push", dependencies=all_guards)
    async def push(session: Session, request: Request) -> dict[str, str]:
        _ensure_writable(session, request)
        async with _session_lock(request, session.id):
            _ensure_writable(session, request)
            await recheck(request)
            if (record := request.app.state.work.record_of(session.id)) and len(record.repos) >= 2:
                raise HTTPException(409, words.NOT_OFFERED)
            opts = await tried(request.app.state.work.git_options(session.id, session.workspace_path, git_work.PUSH_HOOKS))
            opts.update(getattr(request.state, "push", {}))
            pushed = await tried(git_work.push(session.workspace_path, **opts))
            request.app.state.work.look_soon(session.id)
            return {"pushed": pushed}

    @app.post("/api/sessions/{session_id}/git/bring-back", dependencies=all_guards)
    async def bring_back(session: Session, request: Request) -> dict[str, str]:
        _ensure_writable(session, request)
        async with _session_lock(request, session.id):
            _ensure_writable(session, request)
            await recheck(request)
            if (record := request.app.state.work.record_of(session.id)) and len(record.repos) >= 2:
                raise HTTPException(409, words.NOT_OFFERED)
            if session.copy_of is None or not session.is_in_copy:
                raise HTTPException(status_code=409, detail="This session doesn’t have a copy.")
            opts = await tried(request.app.state.work.git_options(session.id, session.copy_of, git_work.MERGE_HOOKS))
            keeper = request.app.state.work
            async with keeper.lander._turn_lock(session.copy_of):
                await recheck(request)
                from .work import active_guard_findings
                if not hasattr(request.state, "receipt"):
                    await keeper.look(session.id, run_guard=True)
                findings = active_guard_findings(keeper.record_of(session.id))
                reviewed = getattr(request.state, "reviewed_tests", {}).get(session.id)
                if findings and (any(f.clear for f in findings) or reviewed != [f.id for f in findings]):
                    raise HTTPException(409, words.TEST_REVIEW)
                source = await git_work.tip_of(session.workspace_path, "HEAD")
                before = await git_work.tip_of(session.copy_of, "HEAD")
                receipt = uuid.uuid4().hex
                note = f"merge {receipt}"
                into = await tried(git_work.bring_back(session.workspace_path, session.copy_of, receipt=note, **opts))
                # A native merge may fast-forward. Only claim the exact move recorded by this call.
                if record and source and before:
                    log = await git_run.ask(session.copy_of, "reflog", "show", "-2", "--format=%H %gs", f"refs/heads/{into}")
                    rows = (log or "").splitlines()
                    if len(rows) == 2 and rows[1].startswith(before + " ") and rows[0].partition(" ")[2].startswith(note):
                        record.single_landing = SingleLanding(
                            id=receipt, branch=into, before=before, merge=rows[0].split()[0], source=source
                        )
                        await keeper.save(session.id)
            keeper.look_soon(session.id)
            return {"into": into}

    @app.post("/api/sessions/{session_id}/git/branch", dependencies=all_guards)
    async def new_branch(session: Session, body: BranchRequest, request: Request) -> dict[str, str]:
        _ensure_writable(session, request)
        async with _session_lock(request, session.id):
            _ensure_writable(session, request)
            await recheck(request)
            if (record := request.app.state.work.record_of(session.id)) and len(record.repos) >= 2:
                raise HTTPException(409, words.NOT_OFFERED)
            return {"branch": await tried(git_work.new_branch(session.workspace_path, body.name))}

    @app.post("/api/sessions/{session_id}/git/pull-request", dependencies=all_guards)
    async def open_pull_request(session: Session, body: PullRequestRequest, request: Request) -> PullRequest:
        _ensure_writable(session, request)
        async with _session_lock(request, session.id):
            _ensure_writable(session, request)
            await recheck(request)
            if (record := request.app.state.work.record_of(session.id)) and len(record.repos) >= 2:
                raise HTTPException(409, words.NOT_OFFERED)
            keeper = request.app.state.work
            cfg = keeper._chosen.of(keeper.project_of(session))
            opts = await tried(keeper.git_options(session.id, session.workspace_path, git_work.PUSH_HOOKS))
            if cfg.host_kind:
                opts["host_kind"] = cfg.host_kind
            url, account = cfg.bitbucket_binding()
            if url or account:
                opts.update(host_url=url, host_account=account)
            made = await tried(
                git_work.open_pull_request(
                    session.workspace_path, body.title, body.body, draft=body.draft, **opts
                )
            )
            await request.app.state.work.requests.opened(session.id, made)
            return made

    @app.get("/api/sessions/{session_id}/restore", dependencies=look_guards)
    async def look_back(
        session: Session, request: Request, message_id: Annotated[str, Query(pattern=r"^[A-Za-z0-9-]{1,64}$")]
    ) -> Restore | git_multi.MultiRestore:
        if (record := request.app.state.work.record_of(session.id)) and len(record.repos) >= 2:
            async with _session_lock(request, session.id):
                return await tried(git_multi.look_back_multi(record.repos, session.id, message_id))
        return await tried(git_work.look_back(session.workspace_path, session.id, message_id))

    @app.post("/api/sessions/{session_id}/restore", dependencies=all_guards)
    async def go_back(session: Session, body: RestoreRequest, request: Request) -> Restore | git_multi.MultiRestore:
        _ensure_writable(session, request)
        async with _session_lock(request, session.id):
            _ensure_writable(session, request)
            await recheck(request)
            if request.app.state.agent.is_running(session.id):
                raise HTTPException(status_code=409, detail="The agent is still working. Stop it first.")
            for other in await request.app.state.db.list_sessions():
                if other.workspace_path == session.workspace_path and request.app.state.agent.is_running(other.id):
                    raise HTTPException(
                        status_code=409, detail=f"“{other.title}” is working in this folder. Stop it first."
                    )
            keeper = request.app.state.work
            if (record := keeper.record_of(session.id)) and len(record.repos) >= 2:
                if not record.is_copy or session.id in keeper.multi.tasks:
                    raise HTTPException(409, words.NOT_OFFERED)
                found = await tried(git_multi.go_back_multi(record.repos, session.id, body.message_id))
                await keeper.refresh_repos(session.id, record)
            else:
                found = await tried(git_work.go_back(session.workspace_path, session.id, body.message_id))
            if found.files:
                project_path = request.app.state.work.project_of(session)
                extra = [session.workspace_path]
                if session.copy_of:
                    extra.append(session.copy_of)
                try:
                    async with asyncio.timeout(_RECORD_TIMEOUT_SECONDS):
                        if body.message_id == "undo":
                            await request.app.state.agent.outcomes.undo_last_revert(session.id)
                        else:
                            await request.app.state.agent.outcomes.record_revert(
                                session_id=session.id,
                                project_path=project_path,
                                agent_id=session.agent_id,
                                model_id=session.model_id,
                                detail=words.reverted_files(len(found.files)),
                                extra_folders=extra,
                            )
                except Exception as exc:
                    logger.warning("Could not record revert outcome: %s", type(exc).__name__)
            request.app.state.work.look_soon(session.id)
            return found
