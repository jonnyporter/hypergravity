"""Does the steps that a session's work offers.

Only a person starts them, from an app or from `hyg`, and only what is offered at that moment. An
app that shows an old state cannot set something going that nobody has seen."""

from __future__ import annotations

import asyncio
import hmac
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import BaseModel, Field, StrictBool

from . import git_work, words
from .models import AgentID, Asked, SessionSummary, Work
from .rights import DO_ANSWER_STEPS, has_rights
from .work import can_bundle_approval
from .work_checks import CheckProblem
from .work_details import moment
from .work_keeper import _WEB_TOOLS, WorkKeeper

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
    # Matching pending approval IDs in the same project to approve together with `allow`.
    also_asks: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=50)
    # For a commit.
    message: str | None = Field(default=None, max_length=20_000)
    agent: AgentID | None = None
    clean: StrictBool = False


class StepRefused(RuntimeError):
    """It was not done, with a sentence that says why."""


def _is_offered(wanted: StepRequest, work: Work) -> bool:
    if wanted.do == "land" and (
        work.why == "tests_bent" or (work.checks is not None and work.checks.guard_blocked > 0)
    ):
        return False
    offered = {step.do for step in (work.next, *work.also) if step is not None}
    return wanted.do in offered and wanted.why in (None, work.why)


def _bundle_command(record: dict[str, Any]) -> str | None:
    raw_sandboxed = record.get("sandboxed")
    sandboxed = None if raw_sandboxed is None else bool(raw_sandboxed)
    command = record.get("command")
    if not can_bundle_approval(record.get("tool_name"), command, sandboxed):
        return None
    return str(command)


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

    async def land_external(self, session_id: str, message: str | None) -> None:
        """Starts a landing approved via external MCP under the session's lock."""
        async with self.lock_for(session_id):
            if reason := self._keeper.move_lock_reason(session_id):
                raise StepRefused(reason)
            if self._keeper.is_paused(session_id):
                raise StepRefused(words.NOT_OFFERED)
            session = await self._agent.db.get_session(session_id)
            if session is None:
                raise StepRefused(words.NOT_OFFERED)
            if problem := await self._keeper.external_bring_in_problem(session):
                raise StepRefused(problem)
            try:
                await self._keeper.lander.start(session, message)
            except git_work.GitProblem as exc:
                raise StepRefused(str(exc)) from exc

    async def do(
        self,
        session: SessionSummary,
        wanted: StepRequest,
        *,
        rights: str | None,
    ) -> None:
        needed = "answer" if wanted.do in DO_ANSWER_STEPS else "all"
        if not has_rights(rights, needed):
            raise StepRefused(words.INSUFFICIENT_RIGHTS)
        if reason := self._keeper.move_lock_reason(session.id):
            raise StepRefused(reason)
        also: tuple[str, str, str, str, list[str]] | None = None
        async with self.lock_for(session.id):
            if reason := self._keeper.move_lock_reason(session.id):
                raise StepRefused(reason)
            if self._keeper.is_paused(session.id):
                raise StepRefused(words.NOT_OFFERED)
            fresh = await self._agent.db.get_session(session.id)
            if fresh is None:
                raise StepRefused(words.NOT_OFFERED)
            work = self._work(fresh)
            is_answer = wanted.do in ("allow", "refuse", "always_allow", "allow_site")
            if not _is_offered(wanted, work) and not is_answer:
                # The files can have changed since the last look. Nobody is refused for what is no longer so.
                await self._keeper.look(fresh.id)
                work = self._work(fresh)
            if not _is_offered(wanted, work) or (is_answer and (work.asks is None or wanted.asks != work.asks.id)):
                raise StepRefused(words.NOT_OFFERED)
            try:
                also = await self._do(fresh, wanted, work)
            except (git_work.GitProblem, CheckProblem) as exc:
                raise StepRefused(str(exc)) from exc
        if also is not None:
            await self._allow_also(session.id, *also)

    def _work(self, session: SessionSummary) -> Work:
        return self._keeper.work_for(self._agent.with_status(session))

    async def _do(
        self, session: SessionSummary, wanted: StepRequest, work: Work
    ) -> tuple[str, str, str, str, list[str]] | None:
        match wanted.do:
            case "allow" | "refuse" | "always_allow" | "allow_site":
                assert work.asks is not None
                primary = (
                    await self._agent.db.get_approval(work.asks.id)
                    if wanted.do == "allow" and wanted.also_asks
                    else None
                )
                primary_bundle: tuple[str, str, str] | None = None
                if wanted.do == "allow" and primary is not None and not self._keeper.is_tainted(session.id):
                    if (command := _bundle_command(primary)) is not None:
                        if (digest := self._keeper.bundle_digest(work.asks.id, session.id, command)) is not None:
                            if (fresh_primary := await self._agent.db.get_session(session.id)) is not None:
                                primary_bundle = (
                                    self._keeper.project_of(fresh_primary),
                                    fresh_primary.sandbox_policy,
                                    digest,
                                )
                if wanted.do in ("always_allow", "allow_site") and self._keeper.is_tainted(session.id):
                    raise StepRefused(words.NOT_OFFERED)
                if wanted.do == "allow_site" and not await self._keeper.can_allow_site(session.id, work.asks.id):
                    raise StepRefused(words.NOT_OFFERED)
                if wanted.do in ("allow", "always_allow", "allow_site") and session.agent_mode in ("ask", "plan"):
                    approval = await self._agent.db.get_approval(work.asks.id)
                    if approval is not None and (
                        approval["tool_name"] in _WEB_TOOLS
                        or await self._keeper.is_preview_approval_blocked_in_readonly(session, approval)
                    ):
                        raise StepRefused(words.NOT_OFFERED)
                decision = {
                    "allow": "approve",
                    "refuse": "reject",
                    "always_allow": "approve_always",
                    "allow_site": "allow_site",
                }[wanted.do]
                outcome = await self._agent.resolve_approval(
                    work.asks.id, decision, expected_session_id=session.id
                )
                if not outcome.ok:
                    raise StepRefused(words.NOT_OFFERED)
                self._keeper.clear_approval(session.id, work.asks.id)
                if wanted.do != "always_allow" and self._keeper.notifications is not None:
                    await self._keeper.notifications.on_events_resolved(
                        [f"approval:{work.asks.id}"], session_id=session.id
                    )
                if primary_bundle is not None:
                    return (*primary_bundle, work.asks.id, list(wanted.also_asks))
            case "stop":
                await self._stop(session)
            case "go_on" | "retry":
                await self._go_on(session)
            case "switch":
                assert work.next is not None and work.next.agent is not None
                target = wanted.agent or work.next.agent
                if not self._keeper.can_switch_to(session, target):
                    raise StepRefused(words.NOT_OFFERED)
                await self._agent.db.update_session(
                    session.id,
                    agent_id=target,
                    model_id=await self._default_model_of(target),
                )
                await self._go_on(session, Asked(do="hand_over", clean=wanted.clean))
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
        return None

    async def _allow_also(
        self,
        session_id: str,
        project: str,
        sandbox_policy: str,
        primary_digest: str,
        primary_id: str,
        also_asks: list[str],
    ) -> None:
        """Approves matching sibling sandboxed commands outside the primary lock to avoid deadlocks."""
        resolved_by_session: dict[str, list[str]] = {}
        for extra_id in dict.fromkeys(also_asks):
            if not extra_id or extra_id == primary_id:
                continue
            extra = await self._agent.db.get_approval(extra_id)
            if extra is None or extra.get("status") != "pending":
                continue
            other_id = str(extra["session_id"])
            if other_id == session_id:
                continue
            async with self.lock_for(other_id):
                if self._keeper.is_paused(other_id) or self._keeper.is_tainted(other_id):
                    continue
                extra = await self._agent.db.get_approval(extra_id)
                if extra is None or extra.get("status") != "pending" or str(extra["session_id"]) != other_id:
                    continue
                extra_command = _bundle_command(extra)
                if extra_command is None:
                    continue
                extra_digest = self._keeper.bundle_digest(extra_id, other_id, extra_command)
                if extra_digest is None or not hmac.compare_digest(extra_digest, primary_digest):
                    continue
                other = await self._agent.db.get_session(other_id)
                if (
                    other is None
                    or other.sandbox_policy != sandbox_policy
                    or self._keeper.project_of(other) != project
                ):
                    continue
                outcome = await self._agent.resolve_approval(
                    extra_id, "approve", expected_session_id=other_id
                )
                if outcome.ok:
                    self._keeper.clear_approval(other_id, extra_id)
                    resolved_by_session.setdefault(other_id, []).append(f"approval:{extra_id}")
        if resolved_by_session and self._keeper.notifications is not None:
            for sid, event_ids in resolved_by_session.items():
                await self._keeper.notifications.on_events_resolved(event_ids, session_id=sid)

    async def _go_on(self, session: SessionSummary, asked: Asked | None = None) -> None:
        asked = asked or Asked(do="go_on")
        with self._keeper.sending(session.id, asked):
            await self._agent.handle_user_message(session.id, words.GO_ON_MESSAGE, asked=asked)

    async def _stop(self, session: SessionSummary) -> None:
        self._keeper.live(session.id).auto_fix_eligible = False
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
