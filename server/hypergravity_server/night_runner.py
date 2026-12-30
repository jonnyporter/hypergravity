"""Night shift runner and crash-recovery state machine.

Runs queued tasks in isolated Git copies (`git_work.make_copy`) with approved session policies,
taints issue/PR tasks before turn 1, writes every run/step/dispatch transition through `r7-2b`'s
durable journal (`owner_kind = "night"`), verifies chosen checks and `tests_guard` before marking
a task `ready`, and never merges, pushes, replies to pull requests, or sends externally.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiosqlite

from . import git_run, git_work, words
from .db import utc_now
from .git_run import GitProblem
from .models import Asked, LastRun, SessionSummary, Work
from .night_power import KeepAwakeGuard, PowerProbe, PowerStatus
from .night_report import NightReport, build_morning_report
from .night_store import (
    PENDING_KINDS,
    TERMINAL_TASK_STATES,
    NightConflictError,
    NightNonGitError,
    NightStore,
    NightStoreError,
    NightValidationError,
    is_enospc_error,
    verify_git_project,
)
from .projects import Projects
from .work import MAX_TAINT_SOURCES, Facts, WorkRecord, active_guard_findings, clean_taint_source

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .notifications import Notifications
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

_DEFAULT_POLL_INTERVAL = 0.05
_DEFAULT_WAIT_TIMEOUT = 1.0
_ISSUE_REF_RE = re.compile(
    r"(?i)\b(issue|pr|pull\s+request|merge\s+request)\s*(?:#|number\s+)(\d+)\b"
)
_PROJECT_HASH_RE = re.compile(r"(?<![/\w.-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?#\d+)\b")
_URL_ISSUE_PR_RE = re.compile(
    r"https?://(?:www\.)?[^\s/]+/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/"
    r"(?:-/)?(issues|pull|pulls|merge_requests)/(\d+)",
    re.IGNORECASE,
)
_PREFIXED_REF_RE = re.compile(r"(?i)\b(issue|pr):([^\s,;)\]]+)")
_PENDING_ASK_WHYS = frozenset({"approval", "question", "secret"})
_STOPPED_OUTCOMES = frozenset({"error", "cut_off", "turn_limit", "stopped", "empty"})
_RECOVERABLE_TASK_STATES = frozenset({"session_created", "dispatching", "running", "checking"})


async def _default_model(agent_id: str) -> str:
    return "default"


def taint_sources_for_task(task: Mapping[str, Any]) -> list[str]:
    """Extract unique issue and PR taint labels to attach before turn 1."""
    sources: list[str] = []
    project_name = Path(str(task.get("project") or "")).name or "project"

    def add(raw: str) -> None:
        cleaned = clean_taint_source(raw)
        if not cleaned or cleaned in sources or len(sources) >= MAX_TAINT_SOURCES:
            return
        sources.append(cleaned)

    def add_url(match: re.Match[str]) -> None:
        kind = "pr" if match.group(2).lower() != "issues" else "issue"
        add(f"{kind}:{match.group(1)}#{match.group(3)}")

    source = str(task.get("source") or "")
    source_ref = str(task.get("source_ref") or "").strip()
    if source == "issue":
        if source_ref:
            url_match = _URL_ISSUE_PR_RE.search(source_ref)
            if source_ref.lower().startswith(("issue:", "pr:")):
                add(source_ref)
            elif url_match:
                add_url(url_match)
            else:
                add(f"issue:{source_ref}")
        else:
            add(f"issue:{project_name}")
    elif source_ref:
        url_match = _URL_ISSUE_PR_RE.search(source_ref)
        if url_match:
            add_url(url_match)
        elif prefixed := _PREFIXED_REF_RE.fullmatch(source_ref):
            add(f"{prefixed.group(1).lower()}:{prefixed.group(2)}")

    prompt = str(task.get("prompt") or "")
    for match in _URL_ISSUE_PR_RE.finditer(prompt):
        add_url(match)
    for match in _PREFIXED_REF_RE.finditer(prompt):
        add(f"{match.group(1).lower()}:{match.group(2)}")
    for match in _PROJECT_HASH_RE.finditer(prompt):
        ref = match.group(1)
        if not any(existing.endswith(f":{ref}") for existing in sources):
            add(f"issue:{ref}")
    for match in _ISSUE_REF_RE.finditer(prompt):
        kind_word = match.group(1).lower()
        kind = "issue" if kind_word == "issue" else "pr"
        num = match.group(2)
        if not any(existing.endswith(f"#{num}") for existing in sources):
            add(f"{kind}:{project_name}#{num}")

    return sources


@dataclass
class RecoverySummary:
    """Outcome of running `NightRunner.recover()` after startup reconciliation."""

    open_runs: int = 0
    queued: list[str] = field(default_factory=list)
    dispatched: list[str] = field(default_factory=list)
    resumed: list[str] = field(default_factory=list)
    rechecked: list[str] = field(default_factory=list)
    ready: list[str] = field(default_factory=list)
    needs_you: list[str] = field(default_factory=list)
    not_done: list[str] = field(default_factory=list)
    paused: list[str] = field(default_factory=list)
    closed_terminal: list[str] = field(default_factory=list)


@dataclass
class _RunningTask:
    task_id: str
    shift_id: str | None
    run_id: str
    step_run_id: str | None
    session_id: str
    copy_path: str
    project: str
    event: asyncio.Event = field(default_factory=asyncio.Event)
    last_work: Work | None = None


@dataclass
class _EvalDecision:
    action: str  # "wait" | "ready" | "needs_you" | "not_done" | "checking" | "resume"
    pending_kind: str | None = None
    pending_text: str | None = None
    reason: str | None = None
    missing_checks: list[Any] = field(default_factory=list)
    need_guard: bool = False


class NightRunner:
    """Coordinates overnight task execution, power gating, reporting, and restart recovery."""

    def __init__(
        self,
        *,
        agent: AgentRunner,
        keeper: WorkKeeper,
        store: NightStore,
        projects: Projects | None = None,
        probe: PowerProbe | None = None,
        notifications: Notifications | None = None,
        default_model_of: Callable[[str], Awaitable[str]] | None = None,
        on_update: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        poll_interval: float = _DEFAULT_POLL_INTERVAL,
    ) -> None:
        self.agent = agent
        self.db = agent.db
        self.keeper = keeper
        self.store = store
        if self.store.nets is None:
            self.store.nets = self.agent.nets
        self.projects = projects if projects is not None else keeper._chosen
        self.probe = probe if probe is not None else PowerProbe()
        self.notifications = notifications if notifications is not None else keeper.notifications
        self._default_model_of = default_model_of or _default_model
        self._on_update = on_update
        self._poll_interval = max(0.005, float(poll_interval))

        self._active_sessions: dict[str, _RunningTask] = {}
        self._task_locks: dict[str, asyncio.Lock] = {}
        self._background_monitors: set[asyncio.Task[None]] = set()
        self._shift_task: asyncio.Task[NightReport | None] | None = None
        self._current_shift_id: str | None = None
        self._stop_requested = False
        self._pause_requested = False
        self._pause_reason: str | None = None
        self._paused_for_disk = False
        self._last_power: PowerStatus | None = None
        self._sleep_guard = KeepAwakeGuard()

        self.keeper.night = self

    def _sync_keep_awake(self) -> None:
        self._sleep_guard.set_enabled(self.keep_awake)

    @property
    def is_running(self) -> bool:
        return bool(
            (self._shift_task is not None and not self._shift_task.done())
            or self._active_sessions
        )

    @property
    def keep_awake(self) -> bool:
        """Hold macOS sleep assertion only during an active shift on AC power."""
        return bool(
            self._current_shift_id is not None
            and not self._pause_requested
            and not self._stop_requested
            and not self._paused_for_disk
            and self._last_power is not None
            and self._last_power.keep_awake_allowed
            and not self._last_power.on_battery
            and self._last_power.can_start
        )

    def tracks(self, session_id: str) -> bool:
        return session_id in self._active_sessions

    async def on_work(self, session: SessionSummary, work: Work) -> None:
        entry = self._active_sessions.get(session.id)
        if entry is None:
            return
        entry.last_work = work
        entry.event.set()

    def _task_lock(self, task_id: str) -> asyncio.Lock:
        lock = self._task_locks.get(task_id)
        if lock is None:
            lock = asyncio.Lock()
            self._task_locks[task_id] = lock
        return lock

    async def _clear_stop_reason(self, shift_id: str) -> None:
        # `NightStore.update_shift` ignores `stop_reason=None`, so clear it directly on resume.
        async def _op() -> None:
            async with self.db._connect() as conn:
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute(
                    "UPDATE night_shifts SET stop_reason = NULL, stop_reason_json = NULL, updated_at = ? WHERE id = ?",
                    (utc_now(), shift_id),
                )
                await conn.commit()

        await self.store._run_write(_op)

    async def _emit_update(self, shift_id: str | None) -> None:
        if self._on_update is None or not shift_id:
            return
        with suppress(Exception):
            shift = await self.store.get_shift(shift_id)
            if shift is not None:
                await self._on_update(shift)

    async def _check_gate(
        self,
        shift: Mapping[str, Any],
        project_paths: Sequence[str],
        *,
        for_local: bool,
    ) -> tuple[bool, PowerStatus, str | None]:
        status = self.probe.check(
            project_paths=list(dict.fromkeys(p for p in project_paths if p)),
            data_dir=self.db.db_path.parent,
            disk_floor_gb=float(shift["disk_floor_gb"]),
            only_when_idle=bool(shift["only_when_idle"]),
            for_local=for_local,
        )
        self._last_power = status
        self._sync_keep_awake()
        if await self.store.get_disk_paused():
            reason = status.reason if status.disk_low_path else words.NIGHT_DISK_FULL_PAUSE
            self._paused_for_disk = True
            return False, status, reason
        if not status.can_start:
            if status.disk_low_path is not None:
                self._paused_for_disk = True
            return False, status, status.reason or words.NIGHT_DISK_FULL_PAUSE
        if for_local and not status.can_start_local:
            return False, status, status.reason or words.NIGHT_LOW_MEMORY
        self._paused_for_disk = False
        return True, status, None

    async def _has_uncommitted(self, copy_path: str | None, record: WorkRecord | None) -> bool:
        if copy_path and os.path.isdir(copy_path):
            status = await git_run.ask(copy_path, "status", "--porcelain")
            if status is not None:
                return bool(status.strip())
        if record is not None:
            if record.facts is not None:
                return bool(record.facts.open_files > 0)
            return bool(record.touched)
        return False

    async def _ensure_work_record(self, session: SessionSummary) -> WorkRecord | None:
        record = self.keeper.record_of(session.id)
        if record is not None:
            return record
        saved = await self.db.load_work()
        raw = saved.get(session.id)
        if raw:
            with suppress(ValueError):
                loaded = WorkRecord.model_validate_json(raw)
                self.keeper._records[session.id] = loaded
                self.keeper.live(session.id).folder = loaded.folder
                return loaded
        return None

    async def _ensure_taint(self, session: SessionSummary, task: Mapping[str, Any]) -> None:
        await self.keeper.created(session)
        for src in taint_sources_for_task(task):
            await self.keeper.taint(session.id, src)

    async def _begin_nets(
        self,
        session_id: str | None,
        copy_path: str | None,
        project: str | None,
    ) -> None:
        if not session_id:
            return
        folders = [p for p in (copy_path, project) if p and os.path.isdir(p)]
        if folders:
            await self.store.watch_session(session_id, folders, self.agent.nets)

    async def _task_cost_usd(self, session_id: str | None) -> float | None:
        if not session_id:
            return None
        async with self.db._connect() as conn:
            await self.db._configure_conn(conn)
            async with conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'session_outcomes'"
            ) as cur:
                if await cur.fetchone() is None:
                    return None
            try:
                async with conn.execute(
                    """
                    SELECT SUM(COALESCE(estimated_usd, 0.0)), COUNT(estimated_usd)
                    FROM session_outcomes
                    WHERE session_id = ? AND outcome != 'reverted'
                    """,
                    (session_id,),
                ) as cur:
                    row = await cur.fetchone()
            except sqlite3.OperationalError:
                return None
        if row is None or not row[1]:
            return None
        return round(float(row[0] or 0.0), 6)

    async def _finish_step(
        self,
        step_run_id: str | None,
        *,
        task_id: str,
        state: str,
        error: str | None = None,
        result_json: Mapping[str, Any] | None = None,
    ) -> None:
        if not step_run_id:
            return
        with suppress(NightStoreError):
            await self.store.update_task_step(
                step_run_id,
                task_id=task_id,
                state=state,
                ended_at=utc_now(),
                error=error,
                result_json=result_json,
            )

    async def _settle_task(
        self,
        *,
        task_id: str,
        run_id: str | None,
        step_run_id: str | None,
        session_id: str | None,
        copy_path: str | None,
        project: str | None,
        state: str,
        pending_kind: str | None = None,
        pending_text: str | None = None,
        outcome_reason: str | None = None,
        event_detail: Mapping[str, Any] | None = None,
    ) -> None:
        if state not in ("ready", "needs_you", "not_done", "skipped"):
            raise ValueError(f"Unsupported terminal task state: {state!r}")
        await self._begin_nets(session_id, copy_path, project)
        async with self._task_lock(task_id):
            current = await self.store.get_task(task_id)
            if current is None:
                return
            current_state = str(current["state"])
            if current_state in TERMINAL_TASK_STATES:
                if run_id:
                    with suppress(NightStoreError):
                        run_row = await self.store.rules_store.get_run(run_id)
                        if run_row is not None and run_row.get("ended_at") is None:
                            await self.store.update_task_run(
                                run_id,
                                task_id=task_id,
                                state=current_state,
                                ended_at=utc_now(),
                                event_kind="run_closed_terminal",
                                detail_json={"state": current_state},
                            )
                return

            valid_pending_kind = pending_kind if pending_kind in PENDING_KINDS else None
            if state != "needs_you":
                valid_pending_kind = None
                pending_text = None

            cost_usd = await self._task_cost_usd(session_id)
            updates: dict[str, Any] = {
                "state": state,
                "pending_kind": valid_pending_kind,
                "pending_text": pending_text,
                "outcome_reason": outcome_reason,
            }
            if cost_usd is not None:
                updates["cost_usd"] = cost_usd
            await self.store.update_task(task_id, **updates)

            step_state = {
                "ready": "succeeded",
                "needs_you": "waiting" if valid_pending_kind in _PENDING_ASK_WHYS else "failed",
                "not_done": "failed",
                "skipped": "skipped",
            }[state]
            await self._finish_step(
                step_run_id,
                task_id=task_id,
                state=step_state,
                error=outcome_reason or pending_text if state in ("not_done", "needs_you") else None,
                result_json={"state": state, "pending_kind": valid_pending_kind},
            )
            if run_id:
                detail: dict[str, Any] = {
                    "state": state,
                    "session_id": session_id,
                    "pending_kind": valid_pending_kind,
                    "pending_text": pending_text,
                    "outcome_reason": outcome_reason,
                }
                if event_detail:
                    detail.update(event_detail)
                await self.store.update_task_run(
                    run_id,
                    task_id=task_id,
                    state=state,
                    has_result=state == "ready",
                    summary=pending_text or outcome_reason or str(current["title"]),
                    ended_at=utc_now(),
                    event_kind=state,
                    step_run_id=step_run_id,
                    detail_json=detail,
                )

        if session_id:
            self._active_sessions.pop(session_id, None)

    async def _handle_disk_full(
        self,
        exc: BaseException,
        *,
        shift_id: str | None,
        task_id: str | None = None,
        run_id: str | None = None,
        reason: str | None = None,
    ) -> str:
        message = reason or words.NIGHT_DISK_FULL_PAUSE
        self._pause_requested = True
        self._paused_for_disk = True
        self._pause_reason = message
        with suppress(OSError, sqlite3.OperationalError, NightStoreError):
            await self.store.record_disk_full(
                exc,
                run_id=run_id,
                task_id=task_id,
                reason=message,
            )
        if shift_id:
            with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                await self.store.update_shift(
                    shift_id,
                    state="paused",
                    stop_reason=message,
                )
        return message

    async def _find_pending_ask(self, session: SessionSummary) -> tuple[str, str] | None:
        live = self.keeper.live(session.id)
        for asks, line, _ in live.asking.values():
            if self.keeper._is_open(asks):
                return asks.kind, line or words.NIGHT_NEEDS_REVIEW
        work = self.keeper.work_for(self.agent.with_status(session))
        if work.why in _PENDING_ASK_WHYS:
            return work.why, work.line or words.NIGHT_NEEDS_REVIEW
        approvals = await self.db.list_pending_approvals(session.id)
        if approvals:
            ap = approvals[0]
            text = ap.summary or (words.wants_to_run(ap.command) if ap.command else words.wants_to_use(ap.tool_name))
            return "approval", text
        questions = await self.db.list_pending_questions(session.id)
        if questions:
            return "question", questions[0].question or words.NIGHT_NEEDS_REVIEW
        return None

    async def _prior_cancelled_ids(
        self, run_id: str | None
    ) -> tuple[set[str], set[str]]:
        if not run_id:
            return set(), set()
        try:
            async with self.db._connect() as conn:
                await self.db._configure_conn(conn)
                async with conn.execute(
                    """
                    SELECT detail_json FROM rule_journal_events
                    WHERE run_id = ? AND event_kind = 'resumed_after_restart'
                    ORDER BY rowid DESC LIMIT 1
                    """,
                    (run_id,),
                ) as cur:
                    row = await cur.fetchone()
        except sqlite3.OperationalError:
            return set(), set()
        if row is None or not row[0]:
            return set(), set()
        import json

        with suppress(ValueError, TypeError):
            data = json.loads(str(row[0]))
            if isinstance(data, Mapping):
                approvals = {str(v) for v in data.get("prior_cancelled_approval_ids") or ()}
                questions = {str(v) for v in data.get("prior_cancelled_question_ids") or ()}
                return approvals, questions
        return set(), set()

    async def _list_cancelled_ask_ids(self, session_id: str) -> tuple[list[str], list[str]]:
        async with self.db._connect() as conn:
            await self.db._configure_conn(conn)
            async with conn.execute(
                "SELECT id FROM approvals WHERE session_id = ? AND status = 'cancelled'",
                (session_id,),
            ) as cur:
                ap_ids = [str(r[0]) for r in await cur.fetchall()]
            async with conn.execute(
                "SELECT id FROM questions WHERE session_id = ? AND status = 'cancelled'",
                (session_id,),
            ) as cur:
                q_ids = [str(r[0]) for r in await cur.fetchall()]
        return ap_ids, q_ids

    async def _find_cancelled_ask(
        self,
        session_id: str,
        run_started_at: str | None,
        *,
        run_id: str | None = None,
    ) -> tuple[str, str] | None:
        skip_approvals, skip_questions = await self._prior_cancelled_ids(run_id)
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn)
            if run_started_at:
                async with conn.execute(
                    """
                    SELECT id, tool_name, command, summary FROM approvals
                    WHERE session_id = ? AND status = 'cancelled'
                      AND COALESCE(resolved_at, created_at) >= ?
                    ORDER BY COALESCE(resolved_at, created_at) DESC, rowid DESC
                    """,
                    (session_id, run_started_at),
                ) as cur:
                    ap_rows = await cur.fetchall()
                async with conn.execute(
                    """
                    SELECT id, question FROM questions
                    WHERE session_id = ? AND status = 'cancelled'
                      AND COALESCE(resolved_at, created_at) >= ?
                    ORDER BY COALESCE(resolved_at, created_at) DESC, rowid DESC
                    """,
                    (session_id, run_started_at),
                ) as cur:
                    q_rows = await cur.fetchall()
            else:
                async with conn.execute(
                    """
                    SELECT id, tool_name, command, summary FROM approvals
                    WHERE session_id = ? AND status = 'cancelled'
                    ORDER BY COALESCE(resolved_at, created_at) DESC, rowid DESC
                    """,
                    (session_id,),
                ) as cur:
                    ap_rows = await cur.fetchall()
                async with conn.execute(
                    """
                    SELECT id, question FROM questions
                    WHERE session_id = ? AND status = 'cancelled'
                    ORDER BY COALESCE(resolved_at, created_at) DESC, rowid DESC
                    """,
                    (session_id,),
                ) as cur:
                    q_rows = await cur.fetchall()
        ap = next((r for r in ap_rows if str(r["id"]) not in skip_approvals), None)
        if ap is not None:
            summary = str(ap["summary"] or "").strip()
            command = str(ap["command"] or "").strip()
            tool_name = str(ap["tool_name"] or "")
            text = summary or (words.wants_to_run(command) if command else words.wants_to_use(tool_name))
            return "approval", text
        q = next((r for r in q_rows if str(r["id"]) not in skip_questions), None)
        if q is not None:
            return "question", str(q["question"] or "").strip() or words.NIGHT_NEEDS_REVIEW
        return None

    def _failure_reason(self, last_run: LastRun | None, *, has_uncommitted: bool) -> str:
        if last_run is None:
            return words.NIGHT_UNCOMMITTED_SAVED if has_uncommitted else words.NIGHT_NEEDS_REVIEW
        return words.night_task_stopped(
            last_run.outcome,
            last_run.detail,
            has_uncommitted=has_uncommitted,
        )

    async def _evaluate_checks_and_guard(
        self,
        session: SessionSummary,
        record: WorkRecord | None,
        facts: Facts | None,
        project: str,
        *,
        for_recovery: bool,
    ) -> _EvalDecision:
        chosen = list(self.projects.of(project).checks)
        has_engine = bool(self.keeper._engine.is_there)
        if facts is not None and facts.is_repo and facts.clash:
            return _EvalDecision(
                action="needs_you",
                pending_kind="clash",
                pending_text=words.main_changed_same_lines(facts.target, facts.clash),
            )
        if facts is None:
            if chosen:
                if has_engine and record is not None:
                    return _EvalDecision(action="checking", missing_checks=chosen, need_guard=True)
                return _EvalDecision(
                    action="needs_you",
                    pending_kind="rounds_exhausted",
                    pending_text=words.NIGHT_CHECKS_UNVERIFIED,
                )
            return _EvalDecision(action="ready")

        if not facts.is_repo or facts.files <= 0:
            if not has_engine and chosen:
                return _EvalDecision(
                    action="needs_you",
                    pending_kind="rounds_exhausted",
                    pending_text=words.NIGHT_CHECKS_UNVERIFIED,
                )
            return _EvalDecision(action="ready")

        tree = facts.tree
        guard_synced = bool(tree and record is not None and record.guard_tree == tree)
        if guard_synced:
            blocked = [f for f in active_guard_findings(record) if f.clear]
            if not blocked and active_guard_findings(record):
                return _EvalDecision(action="needs_you", pending_kind="tests_bent", pending_text=words.TEST_REVIEW)
            if blocked:
                paths = list(dict.fromkeys(f.path for f in blocked))
                return _EvalDecision(
                    action="needs_you",
                    pending_kind="tests_bent",
                    pending_text=words.tests_bent(len(blocked), paths, {f.kind for f in blocked}),
                )

        if chosen:
            chosen_ids = {check.id for check in chosen}
            results = {
                res.check: res
                for res in facts.results
                if res.check in chosen_ids and bool(tree and res.tree == tree)
            }
            bad = [res for res in results.values() if res.state != "passed"]
            if bad:
                work = self.keeper.work_for(self.agent.with_status(session))
                return _EvalDecision(
                    action="needs_you",
                    pending_kind="rounds_exhausted",
                    pending_text=work.line or words.check_failed(bad[0].name, len(bad) - 1),
                )
            missing = [check for check in chosen if check.id not in results]
            if missing or not guard_synced:
                if for_recovery or missing or not guard_synced:
                    return _EvalDecision(
                        action="checking",
                        missing_checks=missing,
                        need_guard=not guard_synced,
                    )

        if not guard_synced:
            return _EvalDecision(action="checking", missing_checks=[], need_guard=True)

        return _EvalDecision(action="ready")

    async def _evaluate_running(
        self,
        task: Mapping[str, Any],
        session: SessionSummary,
        *,
        for_recovery: bool,
        run_id: str | None = None,
    ) -> _EvalDecision:
        if task.get("pending_kind"):
            return _EvalDecision(
                action="needs_you",
                pending_kind=str(task["pending_kind"]),
                pending_text=str(task.get("pending_text") or words.NIGHT_NEEDS_REVIEW),
            )

        if pending := await self._find_pending_ask(session):
            return _EvalDecision(action="needs_you", pending_kind=pending[0], pending_text=pending[1])

        record = await self._ensure_work_record(session)
        live = self.keeper.live(session.id)
        if not for_recovery and (
            self.agent.is_running(session.id)
            or live.checking is not None
            or live.settling_checks
            or live.is_looking
        ):
            return _EvalDecision(action="wait")

        last_run = session.last_run
        outcome = last_run.outcome if last_run is not None else None
        if for_recovery and outcome in (None, "interrupted"):
            cancelled = await self._find_cancelled_ask(
                session.id, task.get("run_started_at"), run_id=run_id
            )
            if cancelled is not None:
                return _EvalDecision(
                    action="needs_you",
                    pending_kind=cancelled[0],
                    pending_text=cancelled[1],
                )

        copy_path = str(task.get("copy_path") or session.workspace_path)
        project = str(task["project"])

        if record is not None and record.guard is not None:
            work = self.keeper.work_for(self.agent.with_status(session))
            return _EvalDecision(
                action="needs_you",
                pending_kind="guard",
                pending_text=work.line or words.NIGHT_NEEDS_REVIEW,
            )

        has_uncommitted = await self._has_uncommitted(copy_path, record)
        if record is not None and record.limit is not None:
            work = self.keeper.work_for(self.agent.with_status(session))
            reason = work.line or words.limit_used_up(record.limit.name)
            return _EvalDecision(
                action="needs_you" if has_uncommitted else "not_done",
                reason=reason,
                pending_text=reason if has_uncommitted else None,
            )

        facts = record.facts if record is not None else None
        if self.keeper._engine.is_there and record is not None and (
            facts is None or live.is_stale or (facts.tree and record.guard_tree != facts.tree)
        ):
            refreshed = await self.keeper.look(session.id, run_guard=True)
            if refreshed is not None:
                facts = refreshed
                record = self.keeper.record_of(session.id)

        if facts is not None and facts.is_repo and facts.clash:
            return _EvalDecision(
                action="needs_you",
                pending_kind="clash",
                pending_text=words.main_changed_same_lines(facts.target, facts.clash),
            )

        if facts is not None and facts.tree and record is not None and record.guard_tree == facts.tree:
            blocked = [f for f in active_guard_findings(record) if f.clear]
            if not blocked and active_guard_findings(record):
                return _EvalDecision(action="needs_you", pending_kind="tests_bent", pending_text=words.TEST_REVIEW)
            if blocked:
                paths = list(dict.fromkeys(f.path for f in blocked))
                return _EvalDecision(
                    action="needs_you",
                    pending_kind="tests_bent",
                    pending_text=words.tests_bent(len(blocked), paths, {f.kind for f in blocked}),
                )

        last_run = session.last_run
        outcome = last_run.outcome if last_run is not None else None

        if outcome == "completed":
            return await self._evaluate_checks_and_guard(
                session, record, facts, project, for_recovery=for_recovery
            )

        if outcome in _STOPPED_OUTCOMES:
            reason = self._failure_reason(last_run, has_uncommitted=has_uncommitted)
            return _EvalDecision(
                action="needs_you" if has_uncommitted else "not_done",
                reason=reason,
                pending_text=reason if has_uncommitted else None,
            )

        # Interrupted (or missing run outcome) after a restart.
        resumed_count = int(task.get("resumed_count") or 0)
        if outcome == "interrupted" and has_uncommitted and resumed_count == 0:
            # Verify any chosen check failures already stored on facts aren't bypassed by resume.
            if facts is not None and self.projects.of(project).checks:
                chosen_ids = {check.id for check in self.projects.of(project).checks}
                bad = [res for res in facts.results if res.check in chosen_ids and res.state != "passed"]
                if bad:
                    work = self.keeper.work_for(self.agent.with_status(session))
                    return _EvalDecision(
                        action="needs_you",
                        pending_kind="rounds_exhausted",
                        pending_text=work.line or words.check_failed(bad[0].name, len(bad) - 1),
                    )
            return _EvalDecision(action="resume")

        reason = self._failure_reason(last_run, has_uncommitted=has_uncommitted)
        return _EvalDecision(
            action="needs_you",
            reason=reason,
            pending_text=reason,
        )

    async def _run_checking_phase(
        self,
        *,
        task: Mapping[str, Any],
        run_id: str,
        step_run_id: str | None,
        session: SessionSummary,
        decision: _EvalDecision,
    ) -> _EvalDecision:
        task_id = str(task["id"])
        project = str(task["project"])
        await self.store.update_task(task_id, state="checking")
        await self.store.update_task_run(
            run_id,
            task_id=task_id,
            state="checking",
            step_run_id=step_run_id,
            detail_json={"session_id": session.id, "state": "checking"},
        )
        if decision.missing_checks:
            if not self.keeper._engine.is_there:
                return _EvalDecision(
                    action="needs_you",
                    pending_kind="rounds_exhausted",
                    pending_text=words.NIGHT_CHECKS_UNVERIFIED,
                )
            await self.keeper.checker.run(session, decision.missing_checks)
        elif decision.need_guard and self.keeper._engine.is_there:
            await self.keeper.look(session.id, run_guard=True)

        record = await self._ensure_work_record(session)
        facts = record.facts if record is not None else None
        if facts is None and self.keeper._engine.is_there:
            facts = await self.keeper.look(session.id, run_guard=True)
            record = self.keeper.record_of(session.id)

        after = await self._evaluate_checks_and_guard(
            session, record, facts, project, for_recovery=True
        )
        if after.action == "checking":
            # Prevent loops if checks or guard still could not produce a verdict for this tree.
            return _EvalDecision(
                action="needs_you",
                pending_kind="rounds_exhausted",
                pending_text=words.NIGHT_CHECKS_UNVERIFIED,
            )
        return after

    async def _monitor_task(self, entry: _RunningTask) -> None:
        try:
            while True:
                if self._stop_requested:
                    if self.agent.is_running(entry.session_id):
                        with suppress(Exception):
                            await self.agent.stop(entry.session_id)
                    if entry.copy_path and os.path.isdir(entry.copy_path):
                        with suppress(GitProblem, OSError):
                            await git_work.take_snapshot(
                                entry.copy_path,
                                entry.session_id,
                                f"night-stop-{entry.run_id[:8]}",
                            )
                    session = await self.db.get_session(entry.session_id)
                    record = await self._ensure_work_record(session) if session is not None else None
                    uncommitted = await self._has_uncommitted(entry.copy_path, record)
                    await self._settle_task(
                        task_id=entry.task_id,
                        run_id=entry.run_id,
                        step_run_id=entry.step_run_id,
                        session_id=entry.session_id,
                        copy_path=entry.copy_path,
                        project=entry.project,
                        state="needs_you" if uncommitted else "not_done",
                        outcome_reason=(
                            words.NIGHT_UNCOMMITTED_SAVED
                            if uncommitted
                            else words.NIGHT_STOPPED_BY_USER
                        ),
                    )
                    return

                task = await self.store.get_task(entry.task_id)
                if task is None or str(task["state"]) in TERMINAL_TASK_STATES:
                    return
                session = await self.db.get_session(entry.session_id)
                if session is None:
                    await self._settle_task(
                        task_id=entry.task_id,
                        run_id=entry.run_id,
                        step_run_id=entry.step_run_id,
                        session_id=entry.session_id,
                        copy_path=entry.copy_path,
                        project=entry.project,
                        state="not_done",
                        outcome_reason=words.NIGHT_MISSING_SESSION,
                    )
                    return

                live = self.keeper.live(entry.session_id)
                if live.commands:
                    pending_cmds = [t for t in live.commands if not t.done()]
                    if pending_cmds:
                        await asyncio.wait(pending_cmds, timeout=0.5)

                decision = await self._evaluate_running(
                    task, session, for_recovery=False, run_id=entry.run_id
                )
                if decision.action == "checking":
                    decision = await self._run_checking_phase(
                        task=task,
                        run_id=entry.run_id,
                        step_run_id=entry.step_run_id,
                        session=session,
                        decision=decision,
                    )

                if decision.action == "ready":
                    await self._settle_task(
                        task_id=entry.task_id,
                        run_id=entry.run_id,
                        step_run_id=entry.step_run_id,
                        session_id=entry.session_id,
                        copy_path=entry.copy_path,
                        project=entry.project,
                        state="ready",
                    )
                    return
                if decision.action == "needs_you":
                    await self._settle_task(
                        task_id=entry.task_id,
                        run_id=entry.run_id,
                        step_run_id=entry.step_run_id,
                        session_id=entry.session_id,
                        copy_path=entry.copy_path,
                        project=entry.project,
                        state="needs_you",
                        pending_kind=decision.pending_kind,
                        pending_text=decision.pending_text,
                        outcome_reason=decision.reason,
                    )
                    return
                if decision.action == "not_done":
                    await self._settle_task(
                        task_id=entry.task_id,
                        run_id=entry.run_id,
                        step_run_id=entry.step_run_id,
                        session_id=entry.session_id,
                        copy_path=entry.copy_path,
                        project=entry.project,
                        state="not_done",
                        outcome_reason=decision.reason,
                    )
                    return

                entry.event.clear()
                try:
                    await asyncio.wait_for(entry.event.wait(), timeout=self._poll_interval)
                except TimeoutError:
                    pass
        except BaseException as exc:
            if isinstance(exc, asyncio.CancelledError):
                raise
            if is_enospc_error(exc):
                await self._handle_disk_full(
                    exc,
                    shift_id=entry.shift_id,
                    task_id=entry.task_id,
                    run_id=entry.run_id,
                )
                return
            logger.exception("Night task monitor failed for %s", entry.task_id)
            with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                await self._settle_task(
                    task_id=entry.task_id,
                    run_id=entry.run_id,
                    step_run_id=entry.step_run_id,
                    session_id=entry.session_id,
                    copy_path=entry.copy_path,
                    project=entry.project,
                    state="not_done",
                    outcome_reason=words.night_task_stopped("error", str(exc)),
                )
        finally:
            self._active_sessions.pop(entry.session_id, None)

    def _spawn_monitor(self, entry: _RunningTask) -> asyncio.Task[None]:
        self._active_sessions[entry.session_id] = entry
        task = asyncio.create_task(self._monitor_task(entry), name=f"hg-night-{entry.task_id}")
        self._background_monitors.add(task)
        task.add_done_callback(self._background_monitors.discard)
        return task

    def _deferred(self, task: Mapping[str, Any]) -> bool:
        return task.get("fit_state") == "waits"

    async def _runnable(self, tasks: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        ready = []
        for task in tasks:
            if task["state"] not in ("queued", "waiting"):
                continue
            if not self._deferred(task):
                ready.append(task)
            elif task["state"] != "waiting":
                await self.store.update_task(
                    task["id"], state="waiting",
                    defer_reason=task.get("defer_reason") or words.NIGHT_WAIT_NO_AGENT,
                )
        return ready

    async def _launch_task(
        self, shift_id: str, task: Mapping[str, Any]
    ) -> asyncio.Task[None] | None:
        task_id = str(task["id"])
        project_raw = str(task["project"])
        sandbox_policy = str(task.get("sandbox_policy") or "workspace")
        if sandbox_policy == "unrestricted":
            await self._settle_task(
                task_id=task_id,
                run_id=None,
                step_run_id=None,
                session_id=None,
                copy_path=None,
                project=project_raw,
                state="not_done",
                outcome_reason=words.NIGHT_RESTRICTED_SANDBOX,
            )
            return None

        try:
            project = await verify_git_project(project_raw)
        except NightNonGitError as exc:
            await self._settle_task(
                task_id=task_id,
                run_id=None,
                step_run_id=None,
                session_id=None,
                copy_path=None,
                project=project_raw,
                state="not_done",
                outcome_reason=exc.detail,
            )
            return None

        agent_mode = str(task.get("agent_mode") or "auto")
        if agent_mode == "agent":
            agent_mode = "auto"
        auto_approve = bool(task.get("auto_approve", True))
        agent_id = str(task.get("assigned_agent") or task.get("preferred_agent") or "local")
        session_id = str(uuid.uuid4())
        run_id: str | None = None
        step_run_id: str | None = None
        copy_path: str | None = None

        try:
            chosen = task.get("preferred_model")
            if chosen and (agent_id != task.get("preferred_agent") or not self.agent.agents.offers_model(agent_id, chosen)):
                raise ValueError(words.NOT_OFFERED)
            copy_path = await git_work.make_copy(
                project,
                session_id,
                base_commit=str(task["base_commit"]) if task.get("base_commit") else None,
            )
            base_commit = await git_work.tip_of(copy_path, "HEAD")
            model_id = chosen or await self._default_model_of(agent_id)
            await self._begin_nets(session_id, copy_path, project)

            session = await self.db.create_session(
                session_id=session_id,
                title=str(task["title"]),
                workspace_path=copy_path,
                copy_of=project,
                agent_id=agent_id,
                model_id=model_id,
                agent_mode=agent_mode,  # type: ignore[arg-type]
                sandbox_policy=sandbox_policy,  # type: ignore[arg-type]
                auto_approve=auto_approve,
            )
            self.agent.without_apps(session_id)
            await self._ensure_taint(session, task)
            await self.store.update_task(
                task_id,
                session_id=session_id,
                copy_path=copy_path,
                base_commit=base_commit,
                assigned_agent=agent_id,
            )
            run = await self.store.start_task_run(
                task_id,
                session_id=session_id,
                copy_path=copy_path,
                state="session_created",
                summary=str(task["title"]),
                detail_json={
                    "shift_id": shift_id,
                    "session_id": session_id,
                    "agent_id": agent_id,
                    "agent_mode": agent_mode,
                    "sandbox_policy": sandbox_policy,
                    "auto_approve": auto_approve,
                    "base_commit": base_commit,
                    "tainted_by": self.keeper.tainted_by(session_id),
                },
            )
            run_id = str(run["run_id"])
            step = await self.store.begin_task_step(
                run_id,
                task_id=task_id,
                step_id="implement",
                kind="agent",
                effect="local_copy",
                state="running",
                detail_json={"session_id": session_id, "agent_id": agent_id},
            )
            step_run_id = str(step["step_run_id"])
            await self.store.mark_dispatching(
                task_id,
                run_id=run_id,
                session_id=session_id,
                copy_path=copy_path,
                step_run_id=step_run_id,
            )

            entry = _RunningTask(
                task_id=task_id,
                shift_id=shift_id,
                run_id=run_id,
                step_run_id=step_run_id,
                session_id=session_id,
                copy_path=copy_path,
                project=project,
            )
            self._active_sessions[session_id] = entry
            self.keeper.live(session_id).checks_follow = True
            await self.agent.handle_user_message(session_id, str(task["prompt"]))

            async with self._task_lock(task_id):
                fresh_task = await self.store.get_task(task_id)
                if fresh_task is not None and str(fresh_task["state"]) == "dispatching":
                    await self.store.update_task(task_id, state="running")
                    await self.store.update_task_run(
                        run_id,
                        task_id=task_id,
                        state="running",
                        step_run_id=step_run_id,
                        detail_json={"session_id": session_id, "state": "running"},
                    )
            return self._spawn_monitor(entry)
        except BaseException as exc:
            self._active_sessions.pop(session_id, None)
            if is_enospc_error(exc):
                await self._handle_disk_full(
                    exc,
                    shift_id=shift_id,
                    task_id=task_id,
                    run_id=run_id,
                )
                return None
            if isinstance(exc, (GitProblem, OSError, NightStoreError, sqlite3.Error, ValueError)):
                await self._settle_task(
                    task_id=task_id,
                    run_id=run_id,
                    step_run_id=step_run_id,
                    session_id=session_id if run_id else None,
                    copy_path=copy_path,
                    project=project,
                    state="not_done",
                    outcome_reason=words.night_task_stopped("error", str(exc)),
                )
                return None
            raise

    async def _finalize_report_and_notify(
        self,
        shift_id: str,
        *,
        paused: bool,
        stop_reason: str | None = None,
    ) -> NightReport | None:
        report: NightReport | None = None
        tasks = await self.store.list_tasks(shift_id=shift_id)
        project_folders = list(
            dict.fromkeys(
                str(p)
                for task in tasks
                for p in (task.get("copy_path"), task.get("project"))
                if p
            )
        )
        session_ids = list(
            dict.fromkeys(str(task["session_id"]) for task in tasks if task.get("session_id"))
        )
        try:
            report = await build_morning_report(
                self.store,
                shift_id,
                nets=self.agent.nets,
                persist=True,
            )
        except BaseException as exc:
            if is_enospc_error(exc):
                with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                    await self.store.record_disk_full(exc, reason=stop_reason or words.NIGHT_DISK_FULL_PAUSE)
                with suppress(Exception):
                    report = await build_morning_report(
                        self.store,
                        shift_id,
                        nets=self.agent.nets,
                        persist=False,
                    )
            else:
                logger.exception("Could not build morning report for %s", shift_id)

        if self.notifications is not None and report is not None:
            with suppress(Exception):
                await self.notifications.notify_night_report(
                    shift_id=shift_id,
                    ready_count=len(report.ready),
                    needs_you_count=len(report.needs_you),
                    not_done_count=len(report.not_done),
                    stop_reason=stop_reason or report.stop_reason,
                    paused=paused,
                    project_folders=project_folders,
                    session_ids=session_ids,
                )
        await self._emit_update(shift_id)
        return report

    async def start(self, shift_id: str | None = None) -> NightReport | None:
        """Run queued tasks for `shift_id` (or current shift) until complete, paused, or stopped."""
        shift = (
            await self.store.get_shift(shift_id)
            if shift_id is not None
            else await self.store.get_current_shift()
        )
        if shift is None:
            raise NightConflictError("No draft or active night shift exists.")
        sid = str(shift["id"])
        self._current_shift_id = sid
        self._stop_requested = False
        self._pause_requested = False
        self._pause_reason = None
        self._paused_for_disk = False
        self._shift_task = asyncio.current_task()

        try:
            all_tasks = await self.store.list_tasks(shift_id=sid)
            queued = await self._runnable(all_tasks)
            recoverable = [
                t
                for t in all_tasks
                if str(t["state"]) in _RECOVERABLE_TASK_STATES
                and (not t.get("session_id") or str(t["session_id"]) not in self._active_sessions)
            ]
            pending_start = [*recoverable, *queued]
            project_paths = [str(t["project"]) for t in pending_start]
            first_local = bool(
                pending_start
                and str(
                    pending_start[0].get("assigned_agent")
                    or pending_start[0].get("preferred_agent")
                    or "local"
                )
                == "local"
            )
            can_start, _, block_reason = await self._check_gate(
                shift, project_paths, for_local=first_local
            )
            if not can_start:
                reason = block_reason or words.NIGHT_DISK_FULL_PAUSE
                await self.store.update_shift(sid, state="paused", stop_reason=reason)
                for task in queued:
                    await self.store.update_task(
                        str(task["id"]),
                        state="waiting",
                        defer_reason=reason,
                    )
                return await self._finalize_report_and_notify(sid, paused=True, stop_reason=reason)

            started_at = shift.get("started_at") or utc_now()
            await self.store.update_shift(sid, state="working", started_at=started_at)
            if shift.get("stop_reason"):
                await self._clear_stop_reason(sid)
            await self._emit_update(sid)

            active_monitors: set[asyncio.Task[None]] = {
                t for t in self._background_monitors if not t.done()
            }
            while not self._stop_requested and not self._pause_requested:
                tasks = await self.store.list_tasks(shift_id=sid)
                queued = await self._runnable(tasks)
                recoverable = [
                    t
                    for t in tasks
                    if str(t["state"]) in _RECOVERABLE_TASK_STATES
                    and (not t.get("session_id") or str(t["session_id"]) not in self._active_sessions)
                ]
                if not queued and not recoverable and not active_monitors:
                    break

                if recoverable:
                    open_by_task = {
                        str(r["owner_id"]): r for r in await self.store.load_open_runs()
                    }
                    rec_projects = [str(t["project"]) for t in [*recoverable, *queued]]
                    for rec_task in recoverable:
                        if self._stop_requested or self._pause_requested:
                            break
                        rec_tid = str(rec_task["id"])
                        run_row = open_by_task.get(rec_tid)
                        if run_row is None:
                            await self._settle_task(
                                task_id=rec_tid,
                                run_id=None,
                                step_run_id=None,
                                session_id=str(rec_task["session_id"]) if rec_task.get("session_id") else None,
                                copy_path=str(rec_task["copy_path"]) if rec_task.get("copy_path") else None,
                                project=str(rec_task["project"]),
                                state="not_done",
                                outcome_reason=words.NIGHT_MISSING_SESSION,
                            )
                            continue
                        is_local = (
                            str(
                                rec_task.get("assigned_agent")
                                or rec_task.get("preferred_agent")
                                or "local"
                            )
                            == "local"
                        )
                        can_start, power, block_reason = await self._check_gate(
                            shift, rec_projects, for_local=is_local
                        )
                        if not can_start:
                            reason = block_reason or words.NIGHT_DISK_FULL_PAUSE
                            self._pause_requested = True
                            self._pause_reason = reason
                            break
                        if len(active_monitors) >= power.max_parallel:
                            break
                        run_id = str(run_row["run_id"])
                        steps = list(run_row.get("steps") or ())
                        step_run_id = str(steps[-1]["step_run_id"]) if steps else None
                        rec_summary = RecoverySummary()
                        monitor = await self._recover_one(rec_task, run_id, step_run_id, rec_summary)
                        if monitor is not None:
                            active_monitors.add(monitor)
                        if rec_summary.paused:
                            self._pause_requested = True
                            if not self._pause_reason:
                                refreshed_shift = await self.store.get_shift(sid)
                                self._pause_reason = (
                                    str(refreshed_shift["stop_reason"])
                                    if refreshed_shift and refreshed_shift.get("stop_reason")
                                    else words.NIGHT_DISK_FULL_PAUSE
                                )
                            break

                if not self._pause_requested and not self._stop_requested and queued:
                    project_paths = [str(t["project"]) for t in queued]
                    for next_task in queued:
                        if self._stop_requested or self._pause_requested:
                            break
                        is_local = (
                            str(
                                next_task.get("assigned_agent")
                                or next_task.get("preferred_agent")
                                or "local"
                            )
                            == "local"
                        )
                        can_start, power, block_reason = await self._check_gate(
                            shift, project_paths, for_local=is_local
                        )
                        if not can_start:
                            reason = block_reason or words.NIGHT_DISK_FULL_PAUSE
                            self._pause_requested = True
                            self._pause_reason = reason
                            for waiting_task in queued:
                                cur = await self.store.get_task(str(waiting_task["id"]))
                                if cur is not None and str(cur["state"]) in ("queued", "waiting"):
                                    with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                                        await self.store.update_task(
                                            str(waiting_task["id"]),
                                            state="waiting",
                                            defer_reason=reason,
                                        )
                            break
                        if len(active_monitors) >= power.max_parallel:
                            break
                        monitor = await self._launch_task(sid, next_task)
                        if monitor is not None:
                            active_monitors.add(monitor)
                elif not self._pause_requested and not self._stop_requested and not recoverable and active_monitors:
                    # Keep power status fresh while the final task(s) run so keep_awake drops on battery.
                    active_tasks = [t for t in tasks if str(t["state"]) not in TERMINAL_TASK_STATES and not self._deferred(t)]
                    active_projects = [str(t["project"]) for t in active_tasks]
                    any_local = any(
                        str(t.get("assigned_agent") or t.get("preferred_agent") or "local") == "local"
                        for t in active_tasks
                    )
                    await self._check_gate(shift, active_projects, for_local=any_local)

                if self._pause_requested or self._stop_requested:
                    break
                if active_monitors:
                    done, active_monitors = await asyncio.wait(
                        active_monitors,
                        timeout=self._poll_interval,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for finished in done:
                        with suppress(Exception):
                            finished.result()
                else:
                    await asyncio.sleep(self._poll_interval)

            if active_monitors:
                for task in list(active_monitors):
                    if task.done():
                        active_monitors.discard(task)
                if active_monitors:
                    await asyncio.gather(*active_monitors, return_exceptions=True)

            if self._stop_requested:
                reason = self._pause_reason or words.NIGHT_STOPPED_BY_USER
                remaining = await self.store.list_tasks(shift_id=sid, states=("queued", "waiting"))
                for task in remaining:
                    with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                        await self.store.update_task(
                            str(task["id"]),
                            state="waiting",
                            defer_reason=reason,
                        )
                with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                    await self.store.update_shift(
                        sid,
                        state="stopped",
                        ended_at=utc_now(),
                        stop_reason=reason,
                    )
                return await self._finalize_report_and_notify(sid, paused=False, stop_reason=reason)

            if self._pause_requested:
                reason = self._pause_reason or words.NIGHT_DISK_FULL_PAUSE
                with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                    await self.store.update_shift(sid, state="paused", stop_reason=reason)
                return await self._finalize_report_and_notify(sid, paused=True, stop_reason=reason)

            remaining_tasks = await self.store.list_tasks(shift_id=sid)
            if any(str(t["state"]) not in TERMINAL_TASK_STATES for t in remaining_tasks):
                deferred = next(
                    (task.get("defer_reason") for task in remaining_tasks if task["state"] == "waiting"), None
                )
                reason = self._pause_reason or deferred or words.NIGHT_NOT_STARTED
                with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                    await self.store.update_shift(sid, state="paused", stop_reason=reason)
                return await self._finalize_report_and_notify(sid, paused=True, stop_reason=reason)

            await self.store.update_shift(sid, state="completed", ended_at=utc_now())
            return await self._finalize_report_and_notify(sid, paused=False)
        finally:
            self._current_shift_id = None
            self._shift_task = None
            self._sync_keep_awake()

    async def pause(self, reason: str | None = None) -> None:
        self._pause_requested = True
        self._pause_reason = reason or words.NIGHT_NOT_STARTED
        self._sync_keep_awake()
        for entry in list(self._active_sessions.values()):
            entry.event.set()
        if self._current_shift_id:
            with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                await self.store.update_shift(
                    self._current_shift_id,
                    state="paused",
                    stop_reason=self._pause_reason,
                )

    async def stop(self, reason: str | None = None) -> None:
        self._stop_requested = True
        self._pause_reason = reason or words.NIGHT_STOPPED_BY_USER
        self._sync_keep_awake()
        for entry in list(self._active_sessions.values()):
            entry.event.set()
        if self._current_shift_id:
            with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                await self.store.update_shift(
                    self._current_shift_id,
                    state="stopping",
                    stop_reason=self._pause_reason,
                )

    async def close(self) -> None:
        self._sleep_guard.close()
        tasks = list(self._background_monitors)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._background_monitors.clear()
        self._active_sessions.clear()
        if self.keeper.night is self:
            self.keeper.night = None

    # ------------------------------------------------------------------ restart recovery

    async def recover(self, *, wait: bool = True) -> RecoverySummary:
        """Recover open `owner_kind = "night"` runs via `rules_store.load_open_runs`."""
        summary = RecoverySummary()
        open_runs = await self.store.load_open_runs()
        summary.open_runs = len(open_runs)
        monitors: list[asyncio.Task[None]] = []

        for run in open_runs:
            run_id = str(run["run_id"])
            task_id = str(run["owner_id"])
            steps = list(run.get("steps") or ())
            step_run_id = str(steps[-1]["step_run_id"]) if steps else None
            task = await self.store.get_task(task_id)
            if task is None:
                with suppress(NightStoreError):
                    await self.store.rules_store.update_run(
                        run_id,
                        state="not_done",
                        ended_at=utc_now(),
                    )
                summary.closed_terminal.append(task_id)
                continue

            state = str(task["state"])
            if state in TERMINAL_TASK_STATES:
                with suppress(NightStoreError):
                    await self.store.update_task_run(
                        run_id,
                        task_id=task_id,
                        state=state,
                        ended_at=utc_now(),
                        event_kind="run_closed_terminal",
                        detail_json={"state": state},
                    )
                summary.closed_terminal.append(task_id)
                continue

            if state in ("queued", "waiting"):
                summary.queued.append(task_id)
                continue

            monitor = await self._recover_one(task, run_id, step_run_id, summary)
            if monitor is not None:
                monitors.append(monitor)

        if wait and monitors:
            await asyncio.gather(*monitors, return_exceptions=True)
        return summary

    async def _recover_one(
        self,
        task: Mapping[str, Any],
        run_id: str,
        step_run_id: str | None,
        summary: RecoverySummary,
    ) -> asyncio.Task[None] | None:
        task_id = str(task["id"])
        shift_id = str(task["shift_id"]) if task.get("shift_id") else None
        shift = await self.store.get_shift(shift_id) if shift_id else None
        state = str(task["state"])
        session_id = str(task["session_id"]) if task.get("session_id") else None
        copy_path = str(task["copy_path"]) if task.get("copy_path") else None
        project = str(task["project"])

        if not session_id:
            await self._settle_task(
                task_id=task_id,
                run_id=run_id,
                step_run_id=step_run_id,
                session_id=None,
                copy_path=copy_path,
                project=project,
                state="not_done",
                outcome_reason=words.NIGHT_MISSING_SESSION,
            )
            summary.not_done.append(task_id)
            return None

        session = await self.db.get_session(session_id)
        if session is None or (copy_path and not os.path.isdir(copy_path)):
            await self._settle_task(
                task_id=task_id,
                run_id=run_id,
                step_run_id=step_run_id,
                session_id=session_id,
                copy_path=copy_path,
                project=project,
                state="not_done",
                outcome_reason=words.NIGHT_MISSING_SESSION,
            )
            summary.not_done.append(task_id)
            return None

        effective_copy = copy_path or session.workspace_path
        await self._begin_nets(session_id, effective_copy, project)
        await self._ensure_work_record(session)

        is_local = (
            str(task.get("assigned_agent") or session.agent_id or task.get("preferred_agent") or "local")
            == "local"
        )

        async def gate_allows() -> tuple[bool, str | None]:
            if shift is None:
                if await self.store.get_disk_paused():
                    return False, words.NIGHT_DISK_FULL_PAUSE
                return True, None
            allowed, _, reason = await self._check_gate(shift, [project], for_local=is_local)
            return allowed, reason

        if state == "session_created":
            allowed, reason = await gate_allows()
            if not allowed:
                if shift_id:
                    await self.store.update_shift(shift_id, state="paused", stop_reason=reason)
                summary.paused.append(task_id)
                return None
            await self._ensure_taint(session, task)
            await self.store.mark_dispatching(
                task_id,
                run_id=run_id,
                session_id=session_id,
                copy_path=effective_copy,
                step_run_id=step_run_id,
            )
            entry = _RunningTask(
                task_id=task_id,
                shift_id=shift_id,
                run_id=run_id,
                step_run_id=step_run_id,
                session_id=session_id,
                copy_path=effective_copy,
                project=project,
            )
            self._active_sessions[session_id] = entry
            self.keeper.live(session_id).checks_follow = True
            try:
                await self.agent.handle_user_message(session_id, str(task["prompt"]))
            except BaseException as exc:
                self._active_sessions.pop(session_id, None)
                if is_enospc_error(exc):
                    await self._handle_disk_full(
                        exc, shift_id=shift_id, task_id=task_id, run_id=run_id
                    )
                    summary.paused.append(task_id)
                    return None
                raise
            async with self._task_lock(task_id):
                fresh_task = await self.store.get_task(task_id)
                if fresh_task is not None and str(fresh_task["state"]) == "dispatching":
                    await self.store.update_task(task_id, state="running")
                    await self.store.update_task_run(
                        run_id,
                        task_id=task_id,
                        state="running",
                        step_run_id=step_run_id,
                        detail_json={"session_id": session_id, "state": "running", "recovered_from": "session_created"},
                    )
            summary.dispatched.append(task_id)
            return self._spawn_monitor(entry)

        if state == "dispatching":
            messages = await self.db.list_messages(session_id)
            msg_count = int(task.get("dispatch_msg_count") or 0)
            has_user_after = any(msg.role == "user" for msg in messages[msg_count:])
            run_started_at = task.get("run_started_at")
            has_run_after = bool(
                session.last_run is not None
                and run_started_at
                and session.last_run.started_at
                and session.last_run.started_at >= str(run_started_at)
            )
            if has_user_after or has_run_after or self.agent.is_running(session_id):
                await self.store.update_task(task_id, state="running")
                await self.store.update_task_run(
                    run_id,
                    task_id=task_id,
                    state="running",
                    step_run_id=step_run_id,
                    event_kind="dispatch_seen_running",
                    detail_json={"session_id": session_id, "dispatch_msg_count": msg_count},
                )
                task = {**task, "state": "running"}
                state = "running"
            else:
                allowed, reason = await gate_allows()
                if not allowed:
                    if shift_id:
                        await self.store.update_shift(shift_id, state="paused", stop_reason=reason)
                    summary.paused.append(task_id)
                    return None
                await self._ensure_taint(session, task)
                await self.store.record_journal_event(
                    run_id=run_id,
                    task_id=task_id,
                    step_run_id=step_run_id,
                    event_kind="dispatch_retried",
                    detail_json={"session_id": session_id, "dispatch_msg_count": msg_count},
                )
                entry = _RunningTask(
                    task_id=task_id,
                    shift_id=shift_id,
                    run_id=run_id,
                    step_run_id=step_run_id,
                    session_id=session_id,
                    copy_path=effective_copy,
                    project=project,
                )
                self._active_sessions[session_id] = entry
                self.keeper.live(session_id).checks_follow = True
                try:
                    await self.agent.handle_user_message(session_id, str(task["prompt"]))
                except BaseException as exc:
                    self._active_sessions.pop(session_id, None)
                    if is_enospc_error(exc):
                        await self._handle_disk_full(
                            exc, shift_id=shift_id, task_id=task_id, run_id=run_id
                        )
                        summary.paused.append(task_id)
                        return None
                    raise
                async with self._task_lock(task_id):
                    fresh_task = await self.store.get_task(task_id)
                    if fresh_task is not None and str(fresh_task["state"]) == "dispatching":
                        await self.store.update_task(task_id, state="running")
                        await self.store.update_task_run(
                            run_id,
                            task_id=task_id,
                            state="running",
                            step_run_id=step_run_id,
                            detail_json={"session_id": session_id, "state": "running", "recovered_from": "dispatching"},
                        )
                summary.dispatched.append(task_id)
                return self._spawn_monitor(entry)

        if state == "checking":
            record = await self._ensure_work_record(session)
            facts = record.facts if record is not None else None
            if self.keeper._engine.is_there and record is not None and (
                facts is None or (facts.tree and record.guard_tree != facts.tree)
            ):
                facts = await self.keeper.look(session_id, run_guard=True)
                record = self.keeper.record_of(session_id)
            decision = await self._evaluate_checks_and_guard(
                session, record, facts, project, for_recovery=True
            )
            if decision.action == "checking":
                allowed, reason = await gate_allows()
                if not allowed:
                    if shift_id:
                        await self.store.update_shift(shift_id, state="paused", stop_reason=reason)
                    summary.paused.append(task_id)
                    return None
                summary.rechecked.append(task_id)
                decision = await self._run_checking_phase(
                    task=task,
                    run_id=run_id,
                    step_run_id=step_run_id,
                    session=session,
                    decision=decision,
                )
            return await self._apply_recovery_decision(
                task, run_id, step_run_id, session, effective_copy, decision, summary
            )

        # state == "running"
        decision = await self._evaluate_running(
            task, session, for_recovery=True, run_id=run_id
        )
        if decision.action == "checking":
            allowed, reason = await gate_allows()
            if not allowed:
                if shift_id:
                    await self.store.update_shift(shift_id, state="paused", stop_reason=reason)
                summary.paused.append(task_id)
                return None
            summary.rechecked.append(task_id)
            decision = await self._run_checking_phase(
                task=task,
                run_id=run_id,
                step_run_id=step_run_id,
                session=session,
                decision=decision,
            )
        if decision.action == "resume":
            allowed, reason = await gate_allows()
            if not allowed:
                if shift_id:
                    await self.store.update_shift(shift_id, state="paused", stop_reason=reason)
                summary.paused.append(task_id)
                return None
            try:
                snapshot = await git_work.take_snapshot(
                    effective_copy,
                    session_id,
                    f"night-recover-{run_id[:8]}",
                )
            except BaseException as exc:
                if is_enospc_error(exc):
                    await self._handle_disk_full(
                        exc, shift_id=shift_id, task_id=task_id, run_id=run_id
                    )
                    summary.paused.append(task_id)
                    return None
                snapshot = None
            new_resumed = int(task.get("resumed_count") or 0) + 1
            prior_ap_ids, prior_q_ids = await self._list_cancelled_ask_ids(session_id)
            resume_started_at = utc_now()
            await self.store.update_task(
                task_id,
                resumed_count=new_resumed,
                run_started_at=resume_started_at,
                outcome_reason=None,
            )
            await self.store.record_journal_event(
                run_id=run_id,
                task_id=task_id,
                step_run_id=step_run_id,
                event_kind="resumed_after_restart",
                detail_json={
                    "session_id": session_id,
                    "resumed_count": new_resumed,
                    "run_started_at": resume_started_at,
                    "prior_cancelled_approval_ids": prior_ap_ids,
                    "prior_cancelled_question_ids": prior_q_ids,
                    "snapshot": snapshot,
                    "note": words.NIGHT_RESUMED_AFTER_RESTART,
                },
            )
            await self._ensure_taint(session, task)
            entry = _RunningTask(
                task_id=task_id,
                shift_id=shift_id,
                run_id=run_id,
                step_run_id=step_run_id,
                session_id=session_id,
                copy_path=effective_copy,
                project=project,
            )
            self._active_sessions[session_id] = entry
            # `Live.checks_follow` is in-memory only, so restore it before resuming with `GO_ON_MESSAGE`.
            self.keeper.live(session_id).checks_follow = True
            asked = Asked(do="go_on")
            try:
                with self.keeper.sending(session_id, asked):
                    await self.agent.handle_user_message(session_id, words.GO_ON_MESSAGE, asked=asked)
            except BaseException as exc:
                self._active_sessions.pop(session_id, None)
                if is_enospc_error(exc):
                    await self._handle_disk_full(
                        exc, shift_id=shift_id, task_id=task_id, run_id=run_id
                    )
                    summary.paused.append(task_id)
                    return None
                await self._settle_task(
                    task_id=task_id,
                    run_id=run_id,
                    step_run_id=step_run_id,
                    session_id=session_id,
                    copy_path=effective_copy,
                    project=project,
                    state="needs_you",
                    outcome_reason=words.night_task_stopped("error", str(exc), has_uncommitted=True),
                )
                summary.needs_you.append(task_id)
                return None
            summary.resumed.append(task_id)
            return self._spawn_monitor(entry)

        return await self._apply_recovery_decision(
            task, run_id, step_run_id, session, effective_copy, decision, summary
        )

    async def _apply_recovery_decision(
        self,
        task: Mapping[str, Any],
        run_id: str,
        step_run_id: str | None,
        session: SessionSummary,
        copy_path: str,
        decision: _EvalDecision,
        summary: RecoverySummary,
    ) -> asyncio.Task[None] | None:
        task_id = str(task["id"])
        project = str(task["project"])
        if decision.action == "ready":
            await self._settle_task(
                task_id=task_id,
                run_id=run_id,
                step_run_id=step_run_id,
                session_id=session.id,
                copy_path=copy_path,
                project=project,
                state="ready",
            )
            summary.ready.append(task_id)
            return None
        if decision.action == "needs_you":
            await self._settle_task(
                task_id=task_id,
                run_id=run_id,
                step_run_id=step_run_id,
                session_id=session.id,
                copy_path=copy_path,
                project=project,
                state="needs_you",
                pending_kind=decision.pending_kind,
                pending_text=decision.pending_text,
                outcome_reason=decision.reason,
            )
            summary.needs_you.append(task_id)
            return None
        if decision.action == "not_done":
            await self._settle_task(
                task_id=task_id,
                run_id=run_id,
                step_run_id=step_run_id,
                session_id=session.id,
                copy_path=copy_path,
                project=project,
                state="not_done",
                outcome_reason=decision.reason,
            )
            summary.not_done.append(task_id)
            return None
        return None
