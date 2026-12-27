"""Conversation branches share history, never a live worker or its permissions."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from . import branch_store, git_multi, git_work, words
from .models import SessionSummary
from .sure import recheck
from .work import WorkRecord


class Point(BaseModel):
    message_id: str = Field(min_length=1, max_length=256)


class Rewind(Point):
    last_id: str = Field(min_length=1, max_length=256)
    files: bool = False


class Plan(BaseModel):
    before: str = ""
    versions: dict[str, git_work.ReviewedFiles] = Field(default_factory=dict)
    files: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    kept: list[str] = Field(default_factory=list)


def _position(messages: list[tuple[str, str]], mid: str) -> int:
    for index, (key, _) in enumerate(messages):
        if key == mid:
            return index
    raise HTTPException(404, words.MESSAGE_GONE)


def _ours(edits: list[tuple[str, str]], change: list[str]) -> bool:
    # The diff runs from today's files back to the message. Check both ends and every intervening edit.
    now, then, current, original, _ = change
    if not edits or now[1:] not in ("100644", "100755") or then not in ("000000", now[1:]):
        return False
    if then == "000000":
        original = branch_store.blob(b"")
    for prior, written in edits:
        if prior != original:
            return False
        original = written
    return current == original


async def review(request: Request, sid: str, body: Rewind) -> tuple[Plan, int]:
    state = request.app.state
    session = await state.db.get_session(sid)
    if session is None:
        raise HTTPException(404, words.MESSAGE_GONE)
    messages = await branch_store.message_ids(state.db, sid)
    index = _position(messages, body.message_id)
    if messages[-1][0] != body.last_id:
        raise HTTPException(409, words.THREAD_CHANGED)
    plan = Plan()
    if not body.files:
        return plan, index
    # An assistant's steps use the checkpoint from the request that started the turn.
    for mid, role in reversed(messages[:index + 1]):
        if role in ("user", "steer"):
            plan.before = mid
            break
    if not plan.before or not plan.before.replace("-", "").isalnum() or plan.before in {"now", "undo", "before-undo"}:
        raise HTTPException(409, words.NO_MESSAGE_FILES)
    edits = await branch_store.edits_since(state.db, sid, plan.before)
    record = state.work.record_of(sid)
    places = [(session.workspace_path, ".")]
    if record and len(record.repos) >= 2:
        if not record.is_copy:
            raise HTTPException(409, words.NO_MESSAGE_FILES)
        places = [(r.folder or r.path, r.rel_path) for r in record.repos if not r.read_only]
    for folder, rel in places:
        try:
            async with git_work._going_back(folder):
                found, _, now = await git_work._look_back(folder, sid, plan.before)
                tip = await git_work.tip_of(folder, "HEAD")
                changed = await git_work._changed_since(folder, tip, now) if tip else None
        except (git_work.GitProblem, OSError) as exc:
            raise HTTPException(409, words.NO_MESSAGE_FILES) from exc
        allowed = plan.versions[folder] = git_work.ReviewedFiles(tip=tip)
        candidates = {file.path for file in found.files}
        for path, change in found._versions.items():
            name = str(PurePosixPath(rel) / path)
            shown = words.clean_said(state.work._scrub_text(sid, name))
            if (path in candidates and (changed is None or path in changed)
                    and _ours(edits.get(name, []), change)):
                allowed.versions[path] = change
                plan.files.append(shown)
                if change[4] == "D":
                    plan.removed.append(shown)
            else:
                plan.kept.append(shown)
    return plan, index


def _inactive(request: Request, session: SessionSummary) -> None:
    state, sid = request.app.state, session.id
    keeper, agent = state.work, state.agent
    record, live = keeper.record_of(sid), keeper.live(sid)
    if reason := keeper.move_lock_reason(sid):
        raise HTTPException(409, reason)
    if (agent.is_running(sid) or agent._rt(sid).stopping_run_id or any(not s.paused for s in agent.get_queued_steers(sid))
            or sid in state.db.disk_paused or session.has_pending_approval or session.has_pending_question
            or live.pending_send or live.landing or live.asking or keeper.is_paused(sid)
            or sid in keeper.multi.tasks or (record and record.landing_pending)
            or keeper.lander.is_busy(keeper.project_of(session)) or keeper.checkpoints.is_restoring(session.workspace_path)):
        raise HTTPException(409, words.BRANCH_BUSY)


async def _apply(request: Request, session: SessionSummary, plan: Plan) -> None:
    state, sid = request.app.state, session.id
    if not plan.files:
        return
    for other in await state.db.list_sessions():
        if other.workspace_path == session.workspace_path and (
            state.agent.is_running(other.id) or state.work.live(other.id).pending_send
        ):
            raise HTTPException(409, words.BRANCH_BUSY)
    record = state.work.record_of(sid)
    try:
        if record and len(record.repos) >= 2:
            result = await git_multi.go_back_multi(record.repos, sid, plan.before, reviewed=plan.versions)
            if any(r.error for r in result.repos):
                raise HTTPException(409, words.PARTIAL_REWIND)
        else:
            await git_work.go_back(session.workspace_path, sid, plan.before, reviewed=plan.versions[session.workspace_path])
    except (git_work.GitProblem, OSError) as exc:
        raise HTTPException(409, words.FILES_NOT_REWOUND) from exc
    finally:
        state.work.look_soon(sid)


async def split(request: Request, sid: str, body: Point) -> dict[str, Any]:
    state = request.app.state
    keeper, db = state.work, state.db
    rewind = isinstance(body, Rewind)
    async with keeper.step_lock(sid), state.agent._rt(sid).lock:
        source = await db.get_session(sid)
        if source is None:
            raise HTTPException(404, words.MESSAGE_GONE)
        _inactive(request, source)
        messages = await branch_store.message_ids(db, sid)
        index = _position(messages, body.message_id)
        plan = Plan()
        if rewind:
            if not hasattr(request.state, "receipt"):
                raise HTTPException(409, words.SURE_NEEDS_YES)
            await recheck(request)
            plan = request.state.rewind
            await _apply(request, source, plan)
        title = words.fork_title(keeper._scrub_text(sid, source.title), rewind)
        record = keeper.record_of(sid)
        fork = WorkRecord(
            folder=source.copy_of or source.workspace_path, project=keeper.project_of(source), can_go_back=False,
            tainted_by=list(keeper.tainted_by(sid)), agreed=record.agreed if record else None,
            repos=[r.model_copy(update={"folder": "", "facts": None, "touched": [], "request": None, "proven": None})
                   for r in record.repos] if record else [],
        )
        try:
            child = await branch_store.branch(
                db, source, messages, index, rewind=rewind, title=title, work=fork.model_dump_json(exclude_defaults=True),
            )
        except branch_store.Changed:
            raise HTTPException(409, words.PARTIAL_REWIND if plan.files else words.THREAD_CHANGED) from None
        await state.agent.given.follow(sid, child)
        keeper.forked(child, title, fork)
        keeper.tell(sid)
        await state.agent.broadcaster.broadcast(sid, {"type": "conversation_changed"})
    return dict(session_id=sid, fork_id=child, files=plan.files, kept=plan.kept)
