"""Does the steps that a session's work offers.

Only a person starts them, from an app or from `hyg`, and only what is offered at that moment. An
app that shows an old state cannot set something going that nobody has seen."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from . import git_work, words
from .models import Asked, SessionSummary, Work
from .work_checks import CheckProblem
from .work_details import moment
from .work_keeper import WorkKeeper

if TYPE_CHECKING:
    from .agent import AgentRunner

logger = logging.getLogger(__name__)

# The limit starts over a moment later than it was said, now and then.
_LATER = 20.0
_LOOK_EVERY = 30.0


class StepRequest(BaseModel):
    do: str = Field(max_length=40)
    # What the app showed. If something else is true now, nothing is done.
    why: str | None = Field(default=None, max_length=40)
    # Needed to answer a question for a yes, so that the yes is for that one and no other.
    asks: str | None = Field(default=None, max_length=100)
    # For a commit.
    message: str | None = Field(default=None, max_length=20_000)


class StepRefused(RuntimeError):
    """It was not done, with a sentence that says why."""


def _is_offered(wanted: StepRequest, work: Work) -> bool:
    offered = {step.do for step in (work.next, *work.also) if step is not None}
    return wanted.do in offered and wanted.why in (None, work.why)


class WorkSteps:
    def __init__(self, agent: AgentRunner, keeper: WorkKeeper, default_model_of: Callable[[str], Awaitable[str]]) -> None:
        self._agent = agent
        self._keeper = keeper
        self._default_model_of = default_model_of
        self._locks: dict[str, asyncio.Lock] = {}
        self._clock: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._clock = asyncio.create_task(self._watch_the_clock())

    async def close(self) -> None:
        if self._clock is not None:
            self._clock.cancel()
            await asyncio.gather(self._clock, return_exceptions=True)

    def lock_for(self, session_id: str) -> asyncio.Lock:
        return self._locks.setdefault(session_id, asyncio.Lock())

    async def do(self, session: SessionSummary, wanted: StepRequest) -> None:
        async with self.lock_for(session.id):
            if self._keeper.is_paused(session.id):
                raise StepRefused(words.NOT_OFFERED)
            work = self._work(session)
            is_answer = wanted.do in ("allow", "refuse", "always_allow")
            if not _is_offered(wanted, work) and not is_answer:
                # The files can have changed since the last look. Nobody is refused for what is no longer so.
                await self._keeper.look(session.id)
                work = self._work(session)
            if not _is_offered(wanted, work) or (is_answer and (work.asks is None or wanted.asks != work.asks.id)):
                raise StepRefused(words.NOT_OFFERED)
            try:
                await self._do(session, wanted, work)
            except (git_work.GitProblem, CheckProblem) as exc:
                raise StepRefused(str(exc)) from exc

    def _work(self, session: SessionSummary) -> Work:
        return self._keeper.work_for(self._agent.with_status(session))

    async def _do(self, session: SessionSummary, wanted: StepRequest, work: Work) -> None:
        match wanted.do:
            case "allow" | "refuse" | "always_allow":
                assert work.asks is not None
                decision = {"allow": "approve", "refuse": "reject", "always_allow": "approve_always"}[wanted.do]
                outcome = await self._agent.resolve_approval(
                    work.asks.id, decision, expected_session_id=session.id
                )
                if not outcome.ok:
                    raise StepRefused(words.NOT_OFFERED)
            case "stop":
                await self._stop(session)
            case "go_on" | "retry":
                await self._go_on(session)
            case "switch":
                assert work.next is not None and work.next.agent is not None
                await self._agent.db.update_session(
                    session.id,
                    agent_id=work.next.agent,
                    model_id=await self._default_model_of(work.next.agent),
                )
                await self._go_on(session)
            case "wait":
                await self._keeper.wait_for_limit(session.id, True)
            case "check":
                await self._keeper.checker.start(session)
            case "fix_checks":
                await self._keeper.checker.fix(session)
            case "fix_clash":
                await self._keeper.clashes.fix(session)
            case "land":
                await self._keeper.lander.start(session, wanted.message)
            case "clean_up":
                await self._keeper.lander.clean_up(session)
            case "commit":
                await self._commit(session, wanted.message)
            case "push":
                # Work that is in main is pushed with main.
                await git_work.push(session.workspace_path, work.main.branch if work.main else None)
                await self._keeper.look(session.id)
            case _:
                raise StepRefused(words.NEEDS_THE_APP)

    async def _go_on(self, session: SessionSummary) -> None:
        await self._agent.handle_user_message(session.id, words.GO_ON_MESSAGE, asked=Asked(do="go_on"))

    async def _stop(self, session: SessionSummary) -> None:
        if self._agent.is_running(session.id):
            await self._agent.stop(session.id)
        else:
            await self._keeper.lander.stop(session.id)
            await self._keeper.checker.stop(session.id)
        await self._keeper.wait_for_limit(session.id, False)

    async def _commit(self, session: SessionSummary, message: str | None) -> None:
        """In a folder that others share, only what the session itself changed."""
        own = None if session.is_in_copy else self._keeper.own_files(session.id)
        await git_work.commit(session.workspace_path, (message or "").strip() or session.title, only=own)
        await self._keeper.look(session.id)

    # Going on by itself when a limit starts over

    async def _watch_the_clock(self) -> None:
        """Looks at the time again and again, since a Mac that sleeps does not count the seconds."""
        while True:
            now, soonest = datetime.now(UTC), _LOOK_EVERY
            try:
                waiting_later = await self._agent.db.sessions_waiting_later()
            except Exception:
                logger.exception("Could not read sessions waiting for later")
                waiting_later = []
            for session_id, until in waiting_later:
                try:
                    left = (at - now).total_seconds() if (at := moment(until)) else 0.0
                    if left > 0:
                        soonest = min(soonest, left)
                        continue
                    await self._keeper.wake_later(session_id, expected_until=until)
                except Exception:
                    logger.exception("A session could not wake from later")
            for session_id, until in self._keeper.waiting_for_limits():
                left = (at - now).total_seconds() + _LATER if (at := moment(until)) else 0.0
                if left > 0:
                    soonest = min(soonest, left)
                    continue
                try:
                    if session := await self._agent.db.get_session(session_id):
                        await self._keeper.goes_on_by_itself(session_id)
                        await self._go_on(session)
                except Exception:
                    logger.exception("A session could not go on after its limit")
            await asyncio.sleep(soonest)
