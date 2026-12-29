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

from pydantic import BaseModel, Field, PrivateAttr, StrictBool

from . import git_work, i18n, words
from .agents import AGENT_NAMES, LOCAL_AGENT
from .agents.run import _after_clean_tries
from .db import _delete_search_row, utc_now
from .models import AgentID, Asked, SessionSummary, Work, WorkHandover
from .rights import DO_ANSWER_STEPS, has_rights
from .work import can_bundle_approval
from .work_checks import CheckProblem
from .work_details import moment, step_of_plan
from .work_keeper import _WEB_TOOLS, WorkKeeper

if TYPE_CHECKING:
    from .agent import AgentRunner

logger = logging.getLogger(__name__)

# The limit starts over a moment later than it was said, now and then.
_LATER = 20.0
_LOOK_EVERY = 30.0


class StepRequest(BaseModel):
    _confirmed: tuple[str | None, ...] | None = PrivateAttr(default=None)
    _push: dict[str, str | None] = PrivateAttr(default_factory=dict)

    do: str = Field(max_length=40)
    # What the app showed. If something else is true now, nothing is done.
    why: str | None = Field(default=None, max_length=40)
    # Needed to answer a question for a yes, so that the yes is for that one and no other.
    asks: str | None = Field(default=None, max_length=100)
    # Matching pending approval IDs in the same project to approve together with `allow`.
    also_asks: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=50)
    # For a commit.
    message: str | None = Field(default=None, max_length=20_000)
    # Optional target agent for `switch`, validated against `WorkKeeper._helpers()`.
    agent: AgentID | None = None
    model: str | None = Field(default=None, min_length=1, max_length=512)
    # For `switch`: keeps agreed state and progress while dropping failed tries and earlier thread.
    clean: StrictBool = False
    hook_sha256: str | None = Field(default=None, max_length=64)


class StepRefused(RuntimeError):
    """It was not done, with a sentence that says why."""


def _is_offered(wanted: StepRequest, work: Work) -> bool:
    if wanted.do == "land" and (
        work.why == "tests_bent" or (work.checks is not None and work.checks.guard_blocked > 0)
    ):
        return False
    if (
        wanted.do in ("switch", "clean_switch")
        and (wanted.clean or wanted.do == "clean_switch")
        and wanted.agent is not None
        and work.state != "working"
        and work.asks is None
        and wanted.why in (None, work.why)
    ):
        return True
    offered = {step.do for step in (work.next, *work.also) if step is not None}
    return wanted.do in offered and wanted.why in (None, work.why)


def _bundle_command(record: dict[str, Any]) -> str | None:
    raw_sandboxed = record.get("sandboxed")
    sandboxed = None if raw_sandboxed is None else bool(raw_sandboxed)
    command = record.get("command")
    if record.get("serious") or not can_bundle_approval(record.get("tool_name"), command, sandboxed):
        return None
    return str(command)


class WorkSteps:
    def __init__(self, agent: AgentRunner, keeper: WorkKeeper, default_model_of: Callable[[str], Awaitable[str]]) -> None:
        self._agent = agent
        self._keeper = keeper
        self._default_model_of = default_model_of
        self._clock: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._keeper.on_auto_handover = self._auto_handover
        self._clock = asyncio.create_task(self._watch_the_clock())

    async def close(self) -> None:
        if self._keeper.on_auto_handover == self._auto_handover:
            self._keeper.on_auto_handover = None
        if self._clock is not None:
            self._clock.cancel()
            await asyncio.gather(self._clock, return_exceptions=True)

    def lock_for(self, session_id: str) -> asyncio.Lock:
        return self._keeper.step_lock(session_id)

    async def land_external(
        self, session_id: str, message: str | None, *, confirmed: tuple[str | None, ...] | None = None
    ) -> None:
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
                await self._keeper.lander.start(session, message, confirmed=confirmed)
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
        # A foreground commit may hold the step lock while waiting for this exact hook.
        if wanted.asks in self._keeper._hook_folders and wanted.do in ("allow", "refuse", "always_allow"):
            fresh = await self._agent.db.get_session(session.id)
            if not fresh or wanted.also_asks or self._keeper.is_paused(session.id):
                raise StepRefused(words.NOT_OFFERED)
            work = self._work(fresh)
            if not _is_offered(wanted, work) or not work.asks or work.asks.id != wanted.asks:
                raise StepRefused(words.NOT_OFFERED)
            decision = {"allow": "approve", "refuse": "reject", "always_allow": "approve_hook"}[wanted.do]
            result = await self._agent.resolve_approval(
                wanted.asks, decision, expected_session_id=session.id, hook_sha256=wanted.hook_sha256
            )
            if not result.ok:
                raise StepRefused(words.NOT_OFFERED)
            self._keeper.clear_approval(session.id, wanted.asks)
            return
        also: tuple[str, str, str, str, list[str]] | None = None
        async with self.lock_for(session.id):
            if reason := self._keeper.move_lock_reason(session.id):
                raise StepRefused(reason)
            if self._keeper.is_paused(session.id):
                raise StepRefused(words.NOT_OFFERED)
            fresh = await self._agent.db.get_session(session.id)
            if fresh is None:
                raise StepRefused(words.NOT_OFFERED)
            if wanted.do in ("switch", "clean_switch") and wanted.agent in (None, LOCAL_AGENT):
                await self._keeper.refresh_local_models()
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
        record = self._keeper.record_of(session.id)
        if record and len(record.repos) >= 2 and wanted.do in ("land", "commit", "push"):
            raise StepRefused(words.NOT_OFFERED)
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
                if session.id in self._agent.db.disk_paused:
                    if self._agent.is_running(session.id):
                        raise StepRefused(words.NOT_OFFERED)
                    if not await self._agent.resume_after_disk(session.id):
                        await self._go_on(session, fail_on_error=True)
                    return None
                record = self._keeper.record_of(session.id)
                if wanted.do == "go_on" and work.why == "guard" and record is not None and record.guard is not None:
                    prev_guard = record.guard
                    prev_seen = record.seen
                    try:
                        await self._go_on(session, fail_on_error=True)
                    except Exception:
                        record.guard = prev_guard
                        record.seen = prev_seen
                        await self._keeper.save(session.id)
                        self._keeper.tell(session.id)
                        raise
                    await self._keeper.reset_guard_counter(session.id, prev_guard.kind)
                else:
                    await self._go_on(session)
            case "switch" | "clean_switch":
                if session.agent_id == "phone":
                    raise StepRefused(words.NOT_OFFERED)
                helpers = self._keeper._helpers(session)
                allowed = {helper_id: name for helper_id, name, _ in helpers}
                target_agent = (
                    wanted.agent
                    if wanted.agent is not None
                    else (
                        work.next.agent
                        if work.next is not None and work.next.agent is not None
                        else (helpers[0][0] if helpers else None)
                    )
                )
                if not target_agent or target_agent not in allowed:
                    raise StepRefused(words.hand_over_failed(self._agent_label(target_agent or "")))
                await self._switch(
                    session,
                    target_agent=target_agent,
                    model=wanted.model,
                    target_name=allowed[target_agent],
                    clean=bool(wanted.clean or wanted.do == "clean_switch"),
                    auto=False,
                )
            case "wait":
                await self._keeper.wait_for_limit(session.id, True)
            case "check":
                await self._keeper.checker.start(session)
            case "fix_checks":
                await self._keeper.checker.fix(session)
            case "fix_clash":
                await self._keeper.clashes.fix(session, interactive=True)
            case "land":
                await self._keeper.lander.start(session, wanted.message, confirmed=wanted._confirmed)
            case "clean_up":
                await self._keeper.lander.clean_up(session)
            case "commit":
                await self._commit(session, wanted.message)
            case "push":
                # Work that is in main is pushed with main.
                opts = await self._keeper.git_options(session.id, session.workspace_path, git_work.PUSH_HOOKS)
                if wanted._push:
                    opts.update(wanted._push)
                elif work.main:
                    opts["branch"] = work.main.branch
                await git_work.push(session.workspace_path, **opts)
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

    def _agent_label(self, agent_id: str) -> str:
        if agent_id == LOCAL_AGENT:
            if best := self._keeper.best_local_model():
                return best.display_name
            return "this computer"
        for info in self._agent.agents.infos():
            if info.id == agent_id and info.name:
                return info.name
        return AGENT_NAMES.get(agent_id, "that agent")

    def _send_task_running(self, session_id: str) -> bool:
        rt = self._agent._runtimes.get(session_id)
        return rt is not None and rt.active_task is not None and not rt.active_task.done()

    async def _delete_rolled_back_message(self, session_id: str, message_id: str) -> None:
        db = self._agent.db

        async def _op() -> None:
            async with db._connect(isolation_level=None) as conn:
                await db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await _delete_search_row(conn, session_id, "message", message_id)
                    await conn.execute(
                        "DELETE FROM messages WHERE id = ? AND session_id = ?",
                        (message_id, session_id),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        try:
            await db._run_write(_op)
        except Exception:
            logger.warning("Could not delete rolled-back hand-over message %s", message_id)

    async def _switch(
        self,
        session: SessionSummary,
        *,
        target_agent: str,
        target_name: str,
        clean: bool,
        auto: bool,
        model: str | None = None,
    ) -> None:
        prev_agent_id = session.agent_id
        if prev_agent_id == "phone":
            raise StepRefused(words.NOT_OFFERED)
        prev_model_id = session.model_id
        record = self._keeper.record_of(session.id)
        prev_limit = record.limit if record is not None else None
        prev_guard = record.guard if record is not None else None
        prev_reason = record.landing_reason if record is not None else None
        prev_not_landed = record.not_landed if record is not None else None
        prev_landing_pending = record.landing_pending if record is not None else False
        prev_run_files = record.run_files if record is not None else 0
        prev_seen = record.seen if record is not None else True
        live = self._keeper.live(session.id)
        prev_handover = live.handover
        prev_attempted = list(live.attempted_agents)
        prev_auto_switches = live.auto_switches

        if model and not self._agent.agents.offers_model(target_agent, model):
            raise StepRefused(words.hand_over_failed(target_name))
        await self._agent.finish_before_switch(session.id)
        if target_agent == LOCAL_AGENT:
            best = self._keeper.best_local_model()
            if best is None:
                raise StepRefused(words.hand_over_failed(target_name))
            target_model = best.id
        else:
            target_model = model or await self._default_model_of(target_agent)

        if clean or record is None or not record.failed_tries:
            kept_attempts = 0
        else:
            messages = await self._agent.db.list_messages(session.id)
            kept_attempts = len(_after_clean_tries(record.failed_tries, messages))

        with i18n.locale("en"):
            step = step_of_plan(session.plan_steps)
            handover_text = words.hand_over_message(target_name, step, kept_attempts, clean=clean)
            if auto and prev_limit is not None:
                handover_text = f"{words.limit_used_up(prev_limit.name)}. {handover_text}"
        asked = Asked(do="hand_over", auto=auto, clean=clean)
        handover = WorkHandover(
            from_agent=prev_agent_id,
            to_agent=target_agent,
            step=step,
            kept_attempts=kept_attempts,
            clean=clean,
            auto=auto,
            at=utc_now(),
        )
        if (self._agent.is_running(session.id) or self._keeper.is_paused(session.id)
                or (record is not None and record.limit is not prev_limit)):
            raise StepRefused(words.NOT_OFFERED)
        if auto and (
            not self._keeper.auto_handover_enabled()
            or record is None or record.limit is not prev_limit or prev_limit is None
            or prev_limit.goes_on
            or ((until := moment(prev_limit.until)) is not None and until <= datetime.now(UTC))
        ):
            raise StepRefused(words.NOT_OFFERED)
        with self._keeper.sending(session.id, asked) as status:
            updated = await self._agent.db.update_session(
                session.id,
                agent_id=target_agent,
                model_id=target_model,
                bypass=False,
            )
            if updated is None:
                raise StepRefused(words.hand_over_failed(target_name))
            await self._agent.notify_session_updated(
                session.id, model_or_agent_changed=True
            )
            now_utc = datetime.now(UTC)
            limit_active = prev_limit is not None and (
                (limit_until := moment(prev_limit.until)) is None or limit_until > now_utc
            )
            if (
                (auto or (limit_active and prev_limit is not None and prev_limit.agent == prev_agent_id))
                and prev_agent_id not in live.attempted_agents
            ):
                live.attempted_agents.append(prev_agent_id)
            if limit_active and prev_limit is not None and prev_limit.agent not in live.attempted_agents:
                live.attempted_agents.append(prev_limit.agent)
            if auto:
                live.auto_switches += 1
            live.handover = handover
            try:
                await self._agent.handle_user_message(session.id, handover_text, asked=asked)
                if not status.started or (status.failed and not self._send_task_running(session.id)):
                    raise RuntimeError("hand-over send failed")
            except (Exception, asyncio.CancelledError) as exc:
                if self._send_task_running(session.id):
                    # Once the replacement run task is executing, rolling back agent_id would split state.
                    raise
                if status.message_id:
                    await self._delete_rolled_back_message(session.id, status.message_id)
                await self._agent.db.update_session(
                    session.id,
                    agent_id=prev_agent_id,
                    model_id=prev_model_id,
                )
                await self._agent.notify_session_updated(
                    session.id, model_or_agent_changed=True
                )
                if record is not None and (
                    record.limit != prev_limit
                    or record.guard != prev_guard
                    or record.not_landed != prev_not_landed
                    or record.landing_pending != prev_landing_pending
                    or record.run_files != prev_run_files
                    or record.seen != prev_seen
                ):
                    record.limit = prev_limit
                    record.guard = prev_guard
                    record.landing_reason = prev_reason
                    record.not_landed = prev_not_landed
                    record.landing_pending = prev_landing_pending
                    record.run_files = prev_run_files
                    record.seen = prev_seen
                    await self._keeper.save(session.id)
                live.handover = prev_handover
                live.attempted_agents = prev_attempted
                live.auto_switches = prev_auto_switches
                self._keeper.tell(session.id)
                if isinstance(exc, (StepRefused, asyncio.CancelledError)):
                    raise
                raise StepRefused(words.hand_over_failed(target_name)) from exc

    async def _auto_handover(self, session_id: str) -> None:
        async with self.lock_for(session_id):
            if self._keeper.is_paused(session_id) or not self._keeper.auto_handover_enabled():
                return
            if not self._keeper.can_auto_switch(session_id) or self._agent.is_running(session_id):
                return
            fresh = await self._agent.db.get_session(session_id)
            if fresh is None:
                return
            record = self._keeper.record_of(session_id)
            if record is None or record.limit is None or record.limit.goes_on:
                return
            limit = record.limit
            if (until := moment(limit.until)) is not None and until <= datetime.now(UTC):
                return
            work = self._work(fresh)
            if work.why != "limit" or self._keeper.is_racing(session_id):
                return
            await self._keeper.refresh_local_models(force=True)
            if (
                self._keeper.is_paused(session_id)
                or not self._keeper.auto_handover_enabled()
                or not self._keeper.can_auto_switch(session_id)
                or self._agent.is_running(session_id)
                or self._keeper.record_of(session_id) is not record
                or record.limit is not limit
            ):
                return
            if (until := moment(limit.until)) is not None and until <= datetime.now(UTC):
                return
            fresh = await self._agent.db.get_session(session_id)
            if fresh is None:
                return
            fresh_work = self._work(fresh)
            if fresh_work.why != "limit" or self._keeper.is_racing(session_id):
                return
            helpers = self._keeper._helpers(fresh)
            if not helpers:
                return
            for target_agent, target_name, _ in helpers:
                if (
                    self._keeper.is_paused(session_id)
                    or not self._keeper.auto_handover_enabled()
                    or not self._keeper.can_auto_switch(session_id)
                    or self._agent.is_running(session_id)
                    or self._keeper.record_of(session_id) is not record
                    or record.limit is not limit
                ):
                    return
                if (until := moment(limit.until)) is not None and until <= datetime.now(UTC):
                    return
                try:
                    await self._switch(
                        fresh,
                        target_agent=target_agent,
                        target_name=target_name,
                        clean=False,
                        auto=True,
                    )
                    return
                except StepRefused:
                    logger.info("Auto hand-over to %s was refused for %s", target_agent, session_id)
                    fresh = await self._agent.db.get_session(session_id)
                    if fresh is None:
                        return

    async def _go_on(self, session: SessionSummary, *, fail_on_error: bool = False) -> None:
        asked = Asked(do="go_on")
        with self._keeper.sending(session.id, asked) as status:
            await self._agent.handle_user_message(session.id, words.GO_ON_MESSAGE, asked=asked)
        if fail_on_error and (status.failed or not status.started):
            raise StepRefused(words.NOT_OFFERED)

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
        opts = await self._keeper.git_options(session.id, session.workspace_path, git_work.COMMIT_HOOKS)
        cfg = self._keeper._chosen.of(self._keeper.project_of(session))
        record = self._keeper.record_of(session.id)
        if cfg.strip_agent_names:
            opts["strip_agent_names"] = True
        if record and record.excluded_parts:
            opts["excluded_parts"] = record.excluded_parts
        sha = await git_work.commit(session.workspace_path, (message or "").strip() or session.title, only=own, **opts)
        await self._keeper.committed(session, sha)
        await self._keeper.look(session.id)

    # Going on by itself when a limit starts over

    async def _watch_the_clock(self) -> None:
        """Looks at the time again and again, since a Mac that sleeps does not count the seconds."""
        db = self._agent.db
        empty_at: int | None = None
        while True:
            now, soonest = datetime.now(UTC), _LOOK_EVERY
            try:
                # Limits live in memory. An empty Later queue needs no SQL until a write.
                revision = db.write_revision
                waiting_later = [] if revision == empty_at else await db.sessions_waiting_later()
                empty_at = None if waiting_later else revision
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
