"""The routes for the state of the work, and for what can be done with it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from .git_api import Session
from .models import SessionSummary, Work
from .work_keeper import WorkKeeper
from .work_steps import StepRefused, StepRequest, WorkSteps


async def as_it_is_now(session: SessionSummary, request: Request) -> SessionSummary:
    """With what is true at this moment, also when it was changed since."""
    state = request.app.state
    newest = await state.db.get_session(session.id) or session
    return state.work.with_work(state.agent.with_status(newest))


def register_work_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    guards = [Depends(require_auth)]

    @app.post("/api/sessions/{session_id}/seen", dependencies=guards)
    async def mark_seen(session: Session, request: Request) -> SessionSummary:
        """A person has looked at the newest state, on any device."""
        keeper: WorkKeeper = request.app.state.work
        await keeper.seen(session.id)
        return await as_it_is_now(session, request)

    @app.post("/api/sessions/{session_id}/do", dependencies=guards, response_model=Work)
    async def do_step(session: Session, body: StepRequest, request: Request) -> Any:
        """One of the steps that are offered now. Otherwise nothing happens, and the answer has the
        state as it is."""
        steps: WorkSteps = request.app.state.steps
        problem: str | None = None
        try:
            await steps.do(session, body)
        except StepRefused as exc:
            problem = str(exc)
        work = (await as_it_is_now(session, request)).work
        assert work is not None
        if problem is not None:
            return JSONResponse(status_code=409, content={"detail": problem, "work": work.model_dump()})
        return work
