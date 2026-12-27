"""Brings finished work into main: commits it, takes in what is new there, checks it, merges it, and
looks whether every line has arrived.

One at a time for each project, in the order in which they were sent. Main stays untouched until
everything before that has worked. Batch merges persist in `merge_batches`, detach clashing sessions
to resolve with both goals while non-clashing work continues, and halt if lines go missing in main.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from . import git_merge, git_multi, git_run, git_work, words
from .agents import AGENT_NAMES
from .db import utc_now
from .engine import EngineProblem
from .files.hiding import without_secrets
from .files.where import bring_keys
from .git_run import GitProblem, ask
from .git_work import project_of
from .models import Asked, SessionSummary, SolvedPlace, WorkLanding
from .projects import ChosenCheck, Projects
from .tests_guard import compare
from .tools import WorkspaceSecurityError, command_profile
from .work import IDLE_ROUNDS, GOES_TO_ITS_END, CheckResult, Facts, SingleLanding, WorkRecord, said_by, active_guard_findings
from .work import GuardFinding
from .work_checks import _guard_finding, _load_guard_blobs

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .groups import Groups
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

# So often it begins again when main has moved in the meantime.
_TRIES = 3
# Maximum automatic clash resolution rounds per session inside a batch.
_MAX_GOAL_CHARS = 500
_MAX_GOALS = 6


class _NotLanded(Exception):
    """It has to wait for a person, for a reason that no other state tells."""


class MergeQueueEligible(BaseModel):
    session_id: str
    title: str
    why: Literal["checked", "no_checks"]
    tip: str | None = None
    tree: str | None = None
    parent_branch: str | None = None
    behind: int = 0


class MergeQueueItem(BaseModel):
    session_id: str
    title: str
    place: int
    step: str
    line: str
    parent_branch: str | None = None
    resolve_round: int = 0


class MergeQueue(BaseModel):
    batch_id: str | None = None
    auto_resolve: bool = True
    state: str | None = None
    reason: str | None = None
    eligible: list[MergeQueueEligible] = Field(default_factory=list)
    items: list[MergeQueueItem] = Field(default_factory=list)


class BatchSessionSpec(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    tip: str = Field(default="", max_length=120)
    tree: str = Field(default="", max_length=120)


class BatchConflict(GitProblem):
    """Rejected whole batch because target or one or more sessions changed or are ineligible."""

    def __init__(
        self,
        detail: str,
        *,
        eligible: list[MergeQueueEligible],
        reasons: dict[str, str],
    ) -> None:
        super().__init__(detail)
        self.eligible = eligible
        self.reasons = reasons


@dataclass(eq=False)
class _Entry:
    session_id: str
    landing: WorkLanding
    task: asyncio.Task[None] | None = None
    started: bool = False
    stopped: bool = False
    batch_id: str | None = None
    finished: bool = False
    reviewed: tuple[str, ...] = ()
    approved: tuple[str | None, str | None] | None = None
    destination: tuple[str | None, str | None] | None = None


@dataclass
class _BatchItem:
    session_id: str
    title: str
    state: Literal["waiting", "active", "resolving", "landed", "failed", "cancelled"] = "waiting"
    step: str = "wait"
    line: str = ""
    parent_branch: str | None = None
    resolve_round: int = 0
    error: str | None = None


@dataclass
class _Batch:
    batch_id: str
    project: str
    target: str
    auto_resolve: bool
    state: Literal["running", "halted", "cancelled", "done"] = "running"
    reason: str | None = None
    items: list[_BatchItem] = field(default_factory=list)
    updated_at: str = ""
    resolving: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    cancelled: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class _AutoResolve:
    batch: _Batch
    session_id: str
    branch: str
    paths: list[str]
    round_number: int


class WorkLander:
    def __init__(
        self,
        agent: AgentRunner,
        projects: Projects,
        keeper: WorkKeeper,
        *,
        origins: Any = None,
    ) -> None:
        self._agent = agent
        self._projects = projects
        self._keeper = keeper
        # Set once Groups is attached so part copies stay protected before target merge.
        self.groups: Groups | None = None
        self._origins_override = origins
        # The ones that wait in each project, behind the one whose turn it is.
        self._lines: dict[str, list[_Entry]] = {}
        self.repo_locks: dict[str, asyncio.Lock] = {}
        self._turns = self.repo_locks
        self._batches: dict[str, _Batch] = {}
        self._batch_starts: dict[str, asyncio.Lock] = {}

    def _origins(self) -> Any:
        return self._origins_override if self._origins_override is not None else getattr(self._keeper, "origins", None)

    async def load_batches(self) -> None:
        """Restores the newest active or halted `merge_batches` row per project after restart."""
        rows = await self._agent.db.load_merge_batches()
        seen_projects: set[str] = set()
        halted_batches: list[_Batch] = []
        for row in rows:
            project = os.path.realpath(str(row.get("project") or ""))
            if not project or project in seen_projects or project in self._batches:
                continue
            seen_projects.add(project)
            state = str(row.get("state") or "")
            if state not in ("running", "halted"):
                continue
            batch = _batch_from_row(row, project)
            if batch is None:
                continue
            if batch.state == "running":
                batch.state = "halted"
                batch.reason = batch.reason or words.LANDING_INTERRUPTED
                halted_batches.append(batch)
            self._batches[project] = batch
        for batch in halted_batches:
            await self._save_batch(batch)
        running_batch_ids = {
            batch.batch_id for batch in self._batches.values() if batch.state == "running"
        }
        # Clear stale resolving_clash and batch_id flags left by interrupted or superseded batches.
        for session_id, record in list(self._keeper.records.items()):
            if self._entry(session_id) is not None:
                continue
            if any(session_id in batch.resolving for batch in self._batches.values()):
                continue
            if record.resolving_clash or (
                record.batch_id is not None and record.batch_id not in running_batch_ids
            ):
                record.resolving_clash = False
                record.batch_id = None
                await self._keeper.save(session_id)

    async def start(
        self, session: SessionSummary, message: str | None, *, confirmed: tuple[str | None, ...] | None = None
    ) -> None:
        """Puts it at the end of the line. What comes of it stands in the state of the session."""
        record = self._keeper.record_of(session.id)
        if record is None or self._entry(session.id) is not None or record.resolving_clash:
            raise GitProblem(words.NOT_OFFERED)
        if await self._is_blocked_by_group(session.id):
            raise GitProblem(words.GROUP_PART_LAND_BLOCKED)
        if self._entry(session.id) or record.resolving_clash:
            raise GitProblem(words.NOT_OFFERED)
        project = self._keeper.project_of(session)
        if self._keeper.checkpoints.is_restoring(project):
            raise GitProblem(words.RESTORE_IN_PROGRESS)
        first = words.compares_with(record.facts.target if record.facts and record.facts.target else "main")
        entry = _Entry(session.id, WorkLanding(step="compare", line=first, at=utc_now()))
        if confirmed:
            tip, tree, target, target_tip, *ids = confirmed
            entry.reviewed = tuple(x for x in ids if x)
            entry.approved = tip, tree
            entry.destination = target, target_tip
        self._lines.setdefault(project, []).append(entry)
        self._keeper.live(session.id).landing = entry.landing
        record.not_landed, record.landing_reason, record.landing_pending = None, None, True
        try:
            await self._keeper.save(session.id)
        except (OSError, sqlite3.Error) as exc:
            record.landing_pending = False
            self._finish(project, entry)
            raise GitProblem(str(exc)) from exc
        except BaseException:
            self._finish(project, entry)
            raise
        self._say_who_waits(project)
        entry.task = self._keeper.in_background(self._go(project, entry, (message or "").strip() or session.title))

    async def eligible(
        self,
        project: str,
        *,
        target: str | None = None,
        sessions: dict[str, SessionSummary] | None = None,
    ) -> list[MergeQueueEligible]:
        """Returns sessions ready for batch merge, excluding `unchecked` and blocked sessions."""
        canonical = os.path.realpath(project)
        by_id = (
            sessions
            if sessions is not None
            else {session.id: session for session in await self._agent.db.list_sessions()}
        )
        records = self._project_records(canonical)
        parents = await _resolve_parent_branches(canonical, records, target)
        found: list[MergeQueueEligible] = []
        branch_of: dict[str, str] = {}
        for session_id, record in records.items():
            if self._entry(session_id) is not None or record.resolving_clash:
                continue
            if self._keeper.live(session_id).landing is not None:
                continue
            facts = record.facts
            if facts is None or not facts.is_repo or facts.is_on_target or not facts.target:
                continue
            if target is not None and facts.target != target:
                continue
            session = by_id.get(session_id)
            if session is None:
                continue
            why = self._eligible_why(session)
            if why is None:
                continue
            if facts.branch:
                branch_of[session_id] = facts.branch
            found.append(
                MergeQueueEligible(
                    session_id=session_id,
                    title=session.title,
                    why=why,
                    tip=facts.tip,
                    tree=facts.tree,
                    parent_branch=parents.get(session_id),
                    behind=facts.behind,
                )
            )
        parent_of = {entry.session_id: entry.parent_branch for entry in found}
        return _order_stacked(found, lambda entry: entry.session_id, branch_of, parent_of)

    async def queue_picture(self, project: str, *, target: str | None = None) -> MergeQueue:
        """Snapshot of eligible sessions and active or halted batch rows for `GET /api/project`."""
        canonical = os.path.realpath(project)
        records = self._project_records(canonical)
        parents = await _resolve_parent_branches(canonical, records, target)
        eligible = await self.eligible(canonical, target=target)
        batch = self._batch_for(canonical)
        items: list[MergeQueueItem] = []
        in_lines: set[str] = set()
        for known, entries in self._lines.items():
            if os.path.realpath(known) != canonical:
                continue
            for entry in entries:
                in_lines.add(entry.session_id)
                record = records.get(entry.session_id)
                items.append(
                    MergeQueueItem(
                        session_id=entry.session_id,
                        title=self._keeper.live(entry.session_id).title,
                        place=len(items) + 1,
                        step=entry.landing.step,
                        line=entry.landing.line,
                        parent_branch=parents.get(entry.session_id),
                        resolve_round=_shown_round(record.resolve_round) if record is not None else 0,
                    )
                )
        if batch is not None and batch.state == "running":
            for item in batch.items:
                if item.state == "resolving" and item.session_id not in in_lines:
                    items.append(
                        MergeQueueItem(
                            session_id=item.session_id,
                            title=item.title,
                            place=len(items) + 1,
                            step="resolve",
                            line=words.resolving_clash(item.resolve_round),
                            parent_branch=item.parent_branch or parents.get(item.session_id),
                            resolve_round=_shown_round(item.resolve_round),
                        )
                    )
            return MergeQueue(
                batch_id=batch.batch_id,
                auto_resolve=batch.auto_resolve,
                state=batch.state,
                reason=batch.reason,
                eligible=eligible,
                items=items,
            )
        if batch is not None and batch.state == "halted":
            halted_items = list(items)
            for item in batch.items:
                if item.session_id in in_lines:
                    continue
                if item.state in ("failed", "resolving", "waiting", "active") or item.step == "cancelled":
                    halted_items.append(
                        MergeQueueItem(
                            session_id=item.session_id,
                            title=item.title,
                            place=len(halted_items) + 1,
                            step=item.step,
                            line=item.line or (item.error or ""),
                            parent_branch=item.parent_branch or parents.get(item.session_id),
                            resolve_round=_shown_round(item.resolve_round),
                        )
                    )
            return MergeQueue(
                batch_id=batch.batch_id,
                auto_resolve=batch.auto_resolve,
                state=batch.state,
                reason=batch.reason,
                eligible=eligible,
                items=halted_items,
            )
        return MergeQueue(eligible=eligible, items=items)

    async def start_batch(
        self,
        path: str,
        target: str,
        sessions: Sequence[BatchSessionSpec | dict[str, Any]],
        *,
        reviewed: dict[str, list[str]] | None = None,
        auto_resolve: bool = True,
    ) -> dict[str, Any]:
        """Validates exact `(id, tip, tree, target)` snapshots atomically and starts a merge batch."""
        project = await project_of(path)
        if self._keeper.checkpoints.is_restoring(project):
            raise GitProblem(words.RESTORE_IN_PROGRESS)
        start_lock = self._batch_starts.setdefault(project, asyncio.Lock())
        async with start_lock:
            existing = self._batch_for(project)
            if existing is not None and (
                existing.state == "running"
                or self._has_entries_for_batch(existing.batch_id)
                or existing.resolving
            ):
                raise BatchConflict(
                    words.BATCH_ALREADY_RUNNING,
                    eligible=await self.eligible(project, target=target),
                    reasons={},
                )
            specs = [
                item if isinstance(item, BatchSessionSpec) else BatchSessionSpec.model_validate(item)
                for item in sessions
            ]
            if not specs:
                raise BatchConflict(
                    words.BATCH_EMPTY,
                    eligible=await self.eligible(project, target=target),
                    reasons={},
                )
            target_tip = await git_work.tip_of(project, f"refs/heads/{target}")
            if not target_tip:
                raise BatchConflict(
                    words.BATCH_TARGET_CHANGED,
                    eligible=await self.eligible(project),
                    reasons={spec.id: words.BATCH_TARGET_CHANGED for spec in specs},
                )
            reasons: dict[str, str] = {}
            seen_ids: set[str] = set()
            validated: list[tuple[BatchSessionSpec, SessionSummary, WorkRecord]] = []
            for spec in specs:
                if spec.id in seen_ids:
                    reasons[spec.id] = words.BATCH_NOT_ELIGIBLE
                    continue
                seen_ids.add(spec.id)
                session = await self._agent.db.get_session(spec.id)
                record = self._keeper.record_of(spec.id)
                if (
                    session is None
                    or record is None
                    or self._keeper.is_paused(spec.id)
                    or os.path.realpath(self._keeper.project_of(session)) != project
                ):
                    reasons[spec.id] = words.BATCH_NOT_ELIGIBLE
                    continue
                live = self._keeper.live(spec.id)
                if (
                    self._agent.is_running(spec.id)
                    or live.checking is not None
                    or live.landing is not None
                    or self._entry(spec.id) is not None
                    or record.resolving_clash
                    or any(record.excluded_parts.values())
                ):
                    reasons[spec.id] = words.BATCH_NOT_ELIGIBLE
                    continue
                await self._keeper.look(spec.id)
                session = await self._agent.db.get_session(spec.id)
                record = self._keeper.record_of(spec.id)
                if session is None or record is None or self._keeper.is_paused(spec.id):
                    reasons[spec.id] = words.BATCH_STATE_CHANGED
                    continue
                facts = record.facts
                if facts is None or not facts.is_repo or facts.is_on_target:
                    reasons[spec.id] = words.BATCH_NOT_ELIGIBLE
                    continue
                if facts.target != target:
                    reasons[spec.id] = words.BATCH_TARGET_CHANGED
                    continue
                if not facts.tip or facts.tip != spec.tip or not facts.tree or facts.tree != spec.tree:
                    reasons[spec.id] = words.BATCH_STATE_CHANGED
                    continue
                if await self._is_blocked_by_group(session.id) or self._eligible_why(session) is None:
                    reasons[spec.id] = words.BATCH_NOT_ELIGIBLE
                    continue
                validated.append((spec, session, record))
            if reasons:
                detail = next(iter(reasons.values()))
                raise BatchConflict(
                    detail,
                    eligible=await self.eligible(project, target=target),
                    reasons=reasons,
                )
            records = self._project_records(project)
            parents = await _resolve_parent_branches(project, records, target)
            # Nothing may await between checking the current records and reserving all entries.
            existing = self._batch_for(project)
            if existing is not None and (
                existing.state == "running"
                or self._has_entries_for_batch(existing.batch_id)
                or existing.resolving
            ):
                raise BatchConflict(
                    words.BATCH_ALREADY_RUNNING,
                    eligible=await self.eligible(project, target=target),
                    reasons={},
                )
            if self._keeper.checkpoints.is_restoring(project):
                raise GitProblem(words.RESTORE_IN_PROGRESS)
            recheck_reasons: dict[str, str] = {}
            for spec, session, record in validated:
                live_now = self._keeper.live(session.id)
                current_rec = self._keeper.record_of(session.id)
                if (
                    current_rec is not record
                    or self._keeper.is_paused(session.id)
                    or self._agent.is_running(session.id)
                    or live_now.checking is not None
                    or live_now.landing is not None
                    or self._entry(session.id) is not None
                    or record.resolving_clash
                    or any(record.excluded_parts.values())
                ):
                    recheck_reasons[spec.id] = words.BATCH_NOT_ELIGIBLE
                    continue
                facts = record.facts
                if (
                    facts is None
                    or not facts.is_repo
                    or facts.is_on_target
                    or facts.target != target
                    or facts.tip != spec.tip
                    or facts.tree != spec.tree
                ):
                    recheck_reasons[spec.id] = words.BATCH_STATE_CHANGED
                    continue
                if self._eligible_why(session) is None:
                    recheck_reasons[spec.id] = words.BATCH_NOT_ELIGIBLE
            if recheck_reasons:
                detail = next(iter(recheck_reasons.values()))
                raise BatchConflict(
                    detail,
                    eligible=await self.eligible(project, target=target),
                    reasons=recheck_reasons,
                )
            branch_of = {
                session.id: record.facts.branch
                for _, session, record in validated
                if record.facts is not None and record.facts.branch
            }
            ordered = _order_stacked(validated, lambda row: row[1].id, branch_of, parents)
            batch_id = uuid.uuid4().hex[:8]
            items = [
                _BatchItem(
                    session_id=session.id,
                    title=session.title,
                    state="waiting",
                    step="compare" if idx == 0 else "wait",
                    line=words.compares_with(target) if idx == 0 else words.waits_for(ordered[idx - 1][1].title),
                    parent_branch=parents.get(session.id),
                )
                for idx, (_, session, _) in enumerate(ordered)
            ]
            batch = _Batch(
                batch_id=batch_id,
                project=project,
                target=target,
                auto_resolve=auto_resolve,
                state="running",
                items=items,
                updated_at=utc_now(),
            )
            # Claim batch, line entries, and live.landing synchronously before awaiting DB writes.
            prev_batch = self._batches.get(project)
            saved_state: list[tuple[str, WorkRecord, tuple[Any, ...]]] = []
            entries: list[tuple[_Entry, SessionSummary]] = []
            line = self._lines.setdefault(project, [])
            for idx, (spec, session, record) in enumerate(ordered):
                saved_state.append(
                    (
                        session.id,
                        record,
                        (
                            record.batch_id,
                            record.resolve_round,
                            record.resolving_clash,
                            record.not_landed,
                            record.landing_reason,
                            record.landing_pending,
                        ),
                    )
                )
                first_line = items[idx].line
                entry = _Entry(
                    session.id,
                    WorkLanding(step=items[idx].step, line=first_line, place=idx + 1, at=utc_now()),
                    batch_id=batch_id,
                    reviewed=tuple((reviewed or {}).get(session.id, ())),
                    approved=(spec.tip, spec.tree),
                )
                record.batch_id = batch_id
                record.resolve_round, record.resolve_idle, record.resolve_best, record.resolve_seen = 0, 0, 0, []
                record.resolving_clash = False
                record.not_landed = None
                record.landing_reason = None
                record.landing_pending = True
                line.append(entry)
                self._keeper.live(session.id).landing = entry.landing
                entries.append((entry, session))
            self._batches[project] = batch
            try:
                await self._save_batch(batch)
                for _, session, _ in ordered:
                    await self._keeper.save(session.id)
            except BaseException as exc:
                for sid, record, prev in saved_state:
                    (
                        record.batch_id,
                        record.resolve_round,
                        record.resolving_clash,
                        record.not_landed,
                        record.landing_reason,
                        record.landing_pending,
                    ) = prev
                for entry, _ in entries:
                    self._finish(project, entry)
                if prev_batch is None:
                    self._batches.pop(project, None)
                else:
                    self._batches[project] = prev_batch
                for sid, _, _ in saved_state:
                    try:
                        await self._keeper.save(sid)
                    except Exception:
                        pass
                try:
                    await self._agent.db.delete_merge_batch(batch_id)
                except Exception:
                    pass
                if isinstance(exc, (OSError, sqlite3.Error)):
                    raise GitProblem(str(exc)) from exc
                raise
            self._say_who_waits(project)
            for entry, session in entries:
                if entry.stopped or batch.cancelled:
                    self._finish(project, entry)
                else:
                    entry.task = self._keeper.in_background(self._go(project, entry, session.title))
            return {"batch_id": batch_id, "queued": [item.session_id for item in batch.items]}

    async def cancel_batch(self, path: str, batch_id: str) -> dict[str, list[str]]:
        """Cancels waiting items, active non-final steps, and detached clash resolutions in `batch_id`."""
        project = await project_of(path)
        current = asyncio.current_task()
        batch = self._batch_for(project)
        if batch is None or batch.batch_id != batch_id:
            row = await self._agent.db.get_merge_batch(batch_id)
            if row is None or os.path.realpath(str(row.get("project") or "")) != project:
                return {"cancelled": [], "finishing": []}
            loaded = _batch_from_row(row, project)
            if loaded is None or loaded.state in ("done", "halted", "cancelled"):
                return {"cancelled": [], "finishing": []}
            loaded.cancelled = True
            loaded.state = "cancelled"
            cancelled_ids: list[str] = []
            for item in loaded.items:
                if item.state in ("waiting", "active", "resolving"):
                    item.state = "cancelled"
                    cancelled_ids.append(item.session_id)
                    if (record := self._keeper.record_of(item.session_id)) is not None and record.batch_id == batch_id:
                        record.batch_id = None
                        record.resolving_clash = False
                        record.landing_pending = False
                        await self._keeper.save(item.session_id)
            await self._save_batch(loaded)
            return {"cancelled": cancelled_ids, "finishing": []}

        if batch.state in ("done", "halted"):
            return {"cancelled": [], "finishing": []}
        was_cancelled = batch.state == "cancelled"
        if was_cancelled and not batch.resolving and not self._has_entries_for_batch(batch_id):
            return {"cancelled": [], "finishing": []}
        batch.cancelled = True
        batch.state = "cancelled"
        cancelled: list[str] = []
        finishing: list[str] = []
        to_wait: list[asyncio.Task[None]] = []
        for known, entries in list(self._lines.items()):
            if os.path.realpath(known) != project:
                continue
            for entry in list(entries):
                if entry.batch_id != batch_id:
                    continue
                if entry.landing.step in GOES_TO_ITS_END:
                    finishing.append(entry.session_id)
                    continue
                entry.stopped = True
                if entry.started and entry.task and entry.task is not current:
                    entry.task.cancel()
                if entry.task and entry.task is not current:
                    to_wait.append(entry.task)
                cancelled.append(entry.session_id)
                if item := _item_of(batch, entry.session_id):
                    item.state = "cancelled"
                if (record := self._keeper.record_of(entry.session_id)) is not None:
                    record.batch_id = None
                    record.resolving_clash = False
                    record.landing_pending = False
        for session_id, task in list(batch.resolving.items()):
            if task is not current:
                task.cancel()
                to_wait.append(task)
            if session_id not in cancelled:
                cancelled.append(session_id)
            if item := _item_of(batch, session_id):
                item.state = "cancelled"
            if (record := self._keeper.record_of(session_id)) is not None:
                record.batch_id = None
                record.resolving_clash = False
                record.landing_pending = False
        # Cancel items restored from disk after a restart that have no live task attached.
        for item in batch.items:
            if (
                item.state in ("waiting", "active", "resolving")
                and item.session_id not in cancelled
                and item.session_id not in finishing
            ):
                item.state = "cancelled"
                cancelled.append(item.session_id)
                if (record := self._keeper.record_of(item.session_id)) is not None:
                    record.batch_id = None
                    record.resolving_clash = False
                    record.landing_pending = False
        if to_wait:
            await asyncio.wait(to_wait)
        for session_id in cancelled:
            if (record := self._keeper.record_of(session_id)) is not None:
                record.batch_id = None
                record.resolving_clash = False
                record.landing_pending = False
                await self._keeper.save(session_id)
        if cancelled or not was_cancelled:
            await self._save_batch(batch)
        return {"cancelled": cancelled, "finishing": finishing}

    async def stop(self, session_id: str) -> None:
        """Takes it out of the line. Once it is being merged, it goes to its end."""
        if task := self.drop(session_id):
            await asyncio.wait([task])

    def is_busy(self, project: str) -> bool:
        """Whether a landing is queued, running, or holds this project's merge lock."""
        canonical = os.path.realpath(project)
        for known, entries in self._lines.items():
            if entries and os.path.realpath(known) == canonical:
                return True
        for known, lock in self.repo_locks.items():
            if lock.locked() and os.path.realpath(known) == canonical:
                return True
        return False

    def drop(self, session_id: str) -> asyncio.Task[None] | None:
        entry = self._entry(session_id)
        if entry is not None:
            if entry.landing.step not in GOES_TO_ITS_END:
                entry.stopped = True
                if entry.started and entry.task:
                    entry.task.cancel()
            return entry.task
        for batch in self._batches.values():
            if task := batch.resolving.get(session_id):
                task.cancel()
                return task
        return None

    def _turn_lock(self, project: str) -> asyncio.Lock:
        canonical = os.path.realpath(project)
        for known, lock in self.repo_locks.items():
            if os.path.realpath(known) == canonical:
                return lock
        lock = asyncio.Lock()
        self.repo_locks[canonical] = lock
        return lock

    async def _is_blocked_by_group(self, session_id: str) -> bool:
        if self.groups is not None and self.groups.is_loaded:
            return self.groups.blocks_session(session_id)
        try:
            async with self._agent.db._connect() as conn:
                async with conn.execute(
                    """
                    SELECT g.state FROM plan_parts p
                    JOIN plan_groups g ON g.id = p.group_id
                    WHERE p.session_id = ?
                    LIMIT 1
                    """,
                    (session_id,),
                ) as cur:
                    row = await cur.fetchone()
        except sqlite3.OperationalError:
            return False
        return row is not None and str(row[0]) != "landed"

    async def _worktree_on(self, project: str, branch: str) -> str | None:
        listed = await git_run.ask(project, "worktree", "list", "--porcelain", "-z")
        if not listed:
            return None
        for entry in listed.split("\0\0"):
            lines = entry.strip("\0").split("\0")
            place = lines[0].removeprefix("worktree ")
            if Path(place).is_dir() and f"branch refs/heads/{branch}" in lines:
                return place
        return None

    async def branch_findings(
        self, project: str, target_tip: str, source_tip: str, *, task: str = "",
        scrub: Callable[[str], str] = without_secrets,
    ) -> list[GuardFinding]:
        try:
            before, after = await _load_guard_blobs(project, target_tip, source_tip, None)
        except (OSError, TimeoutError, GitProblem) as exc:
            logger.warning("tests_guard could not read branch snapshots (%s)", type(exc).__name__)
            raise GitProblem(words.COULD_NOT_LOOK) from exc
        report = await asyncio.to_thread(compare, before, after, task)
        return [_guard_finding(f, scrub) for f in report.findings]

    async def _run_branch_guard(
        self, project: str, target_tip: str, source_tip: str, *, task: str = "",
        reviewed: list[str] | None = None, scrub: Callable[[str], str] = without_secrets,
    ) -> None:
        findings = await self.branch_findings(project, target_tip, source_tip, task=task, scrub=scrub)
        blocked = [finding for finding in findings if finding.clear]
        if blocked:
            paths = list(dict.fromkeys(without_secrets(finding.path) for finding in blocked))
            raise GitProblem(without_secrets(words.tests_bent(len(blocked), paths, {f.kind for f in blocked})))

        if findings and reviewed != [source_tip, target_tip, *(f.id for f in findings)]:
            raise GitProblem(words.TEST_REVIEW)

    async def _run_branch_checks(
        self, source_tip: str, project: str, sandbox_policy: str
    ) -> None:
        chosen = self._projects.of(project).checks
        if not chosen:
            return
        if not self._keeper._engine.is_there:
            raise GitProblem(words.COULD_NOT_LOOK)
        # Keep the detached check tree under copies_folder() so bring_keys() accepts it.
        copies_dir = git_work.copies_folder().resolve()
        await asyncio.to_thread(copies_dir.mkdir, mode=0o700, parents=True, exist_ok=True)
        check_temp = tempfile.TemporaryDirectory(prefix="hg-check-", dir=copies_dir)
        check_path = os.path.join(check_temp.name, "tree")
        try:
            await git_run.do(
                project, *git_work._NO_HOOKS, "worktree", "add", "--quiet", "--detach", check_path, source_tip, limit=300
            )
            await bring_keys(project, check_path)
            for check in chosen:
                try:
                    answer = await self._keeper._engine.ask(
                        "run_check",
                        limit=None,
                        path=check_path,
                        check=check.id,
                        name=check.name,
                        command=check.command,
                        folder=check.folder,
                        sandbox=command_profile(sandbox_policy),
                    )
                except (EngineProblem, WorkspaceSecurityError) as exc:
                    raise GitProblem(without_secrets(words.check_did_not_start(check.name))) from exc
                result = CheckResult(**answer)
                if result.state != "passed":
                    raise GitProblem(without_secrets(said_by(check, result)))
        finally:
            await _cleanup_temp_worktree(project, check_temp)

    async def land_branch(
        self,
        project: str,
        branch: str,
        target: str,
        *,
        work_dir: str | None = None,
        sandbox_policy: str = "workspace",
        task: str = "",
        reviewed: list[str] | None = None,
        scrub: Callable[[str], str] = without_secrets,
    ) -> str:
        """Merges `branch` (such as `hyg/group-<short>`) into `target` as one verified merge."""
        canonical = os.path.realpath(project)
        if not branch or branch.startswith("-") or not target or target.startswith("-"):
            raise GitProblem(words.COULD_NOT_LOOK)
        if branch == target:
            raise GitProblem(words.NOT_OFFERED)
        if self._keeper.checkpoints.is_restoring(canonical):
            raise GitProblem(words.RESTORE_IN_PROGRESS)
        async with self._turn_lock(canonical):
            if self._keeper.checkpoints.is_restoring(canonical):
                raise GitProblem(words.RESTORE_IN_PROGRESS)
            if await git_work.tip_of(canonical, f"refs/heads/{branch}") is None:
                raise GitProblem(words.COULD_NOT_LOOK)
            if await git_work.tip_of(canonical, f"refs/heads/{target}") is None:
                raise GitProblem(words.GROUP_BAD_TARGET)

            temp_dir: tempfile.TemporaryDirectory[str] | None = None
            merge_root: str | None = None
            if work_dir and Path(work_dir).is_dir() and await git_work.current_branch(work_dir) == branch:
                merge_root = work_dir
            else:
                merge_root = await self._worktree_on(canonical, branch)
            try:
                if merge_root is None:
                    temp_dir = tempfile.TemporaryDirectory(prefix="hg-land-")
                    temp_path = os.path.join(temp_dir.name, "tree")
                    await git_run.do(canonical, *git_work._NO_HOOKS, "worktree", "add", "--quiet", temp_path, branch, limit=300)
                    merge_root = temp_path

                for _ in range(_TRIES):
                    if await git_run.ask(merge_root, "status", "--porcelain") != "":
                        raise GitProblem(words.IN_THE_MIDDLE)
                    source_tip = await git_work.tip_of(merge_root, f"refs/heads/{branch}")
                    target_tip = await git_work.tip_of(merge_root, f"refs/heads/{target}")
                    if not source_tip or not target_tip:
                        raise GitProblem(words.COULD_NOT_LOOK)
                    already_code, _, _ = await git_run.run(
                        ["git", "merge-base", "--is-ancestor", source_tip, target_tip],
                        merge_root,
                    )
                    if already_code == 0:
                        return target_tip
                    contains_code, _, _ = await git_run.run(
                        ["git", "merge-base", "--is-ancestor", target_tip, source_tip],
                        merge_root,
                    )
                    if contains_code != 0:
                        try:
                            await git_merge.take_in(merge_root, target)
                        except git_merge.Moved:
                            continue
                        source_tip = await git_work.tip_of(merge_root, f"refs/heads/{branch}")
                        if not source_tip:
                            raise GitProblem(words.COULD_NOT_LOOK)
                    await git_work.refuse_keys_in(merge_root, target_tip, source_tip)
                    await self._run_branch_guard(
                        canonical, target_tip, source_tip, task=task, reviewed=reviewed, scrub=scrub
                    )
                    await self._run_branch_checks(source_tip, canonical, sandbox_policy)
                    if await git_work.tip_of(merge_root, f"refs/heads/{branch}") != source_tip:
                        continue
                    try:
                        return await git_merge.put_into(merge_root, target, target_tip, source_tip)
                    except git_merge.Moved:
                        continue
                raise GitProblem(words.kept_moving(target))
            finally:
                if temp_dir is not None:
                    await _cleanup_temp_worktree(canonical, temp_dir)

    @staticmethod
    async def clean_target(root: str, branch: str) -> bool:
        place = await git_merge._folder_on(root, branch)
        return place is None or (
            not await git_merge._is_busy(place)
            and await ask(place, "symbolic-ref", "HEAD") == f"refs/heads/{branch}"
            and await ask(place, "status", "--porcelain", "-z") == ""
        )

    async def can_undo(self, record: WorkRecord, facts: Facts | None) -> bool:
        last = record.single_landing
        if (not last or not facts or not facts.is_in_main or facts.tip != last.source
                or facts.target != last.branch or facts.target_tip != last.merge or facts.open_files):
            return False
        root = record.root or record.folder
        try:
            if not await self.clean_target(root, last.branch):
                return False
            remote = await ask(root, "for-each-ref", "--count=1", "--format=%(refname)",
                               "--contains", last.merge, "refs/remotes/")
            return remote == "" and await git_work.tip_of(root, f"refs/heads/{last.branch}") == last.merge
        except (GitProblem, OSError):
            return False

    async def undo(self, session: SessionSummary, landing_id: str, tips: dict[str, str], only_safe: bool) -> None:
        sid = session.id
        project = self._keeper.project_of(session)
        async with self._turn_lock(project):
            if self._keeper.checkpoints.is_restoring(project):
                raise GitProblem(words.RESTORE_IN_PROGRESS)
            record = self._keeper.record_of(sid)
            if (not record or len(record.repos) >= 2 or only_safe or self._entry(sid)
                    or self._keeper.is_paused(sid) or self._agent.is_running(sid)
                    or self._keeper.live(sid).checking or record.excluded_parts):
                raise GitProblem(words.NOT_OFFERED)
            last = record.single_landing
            if not last or last.id != landing_id or tips != {last.branch: last.merge}:
                raise GitProblem(words.NOT_OFFERED)
            root = record.root or record.folder
            facts = await self._keeper.look(sid)
            if record.single_landing != last or self._keeper.live(sid).undoable != last.id:
                raise GitProblem(words.SURE_MOVED)
            manifest = await git_multi.build_manifest(root, last.before, last.merge)
            if (record is not self._keeper.record_of(sid) or record.single_landing != last
                    or self._keeper.move_lock_reason(sid) or not await self.can_undo(record, facts)):
                raise GitProblem(words.SURE_MOVED)
            await git_multi.revert_moved(root, last.branch, last.before, last.merge, manifest)
            record.single_landing = record.proven = None
            record.seen = False
            await self._keeper.save(sid)
            await self._keeper.look(sid)
            self._keeper.tell(sid)
            self._keeper.is_news(sid)

    # Its own copy, before and after

    async def clean_up(self, session: SessionSummary, *, always_trash: bool = False) -> None:
        """Takes its copy away, and its branch if Git agrees. The conversation stays where it is."""
        record = self._keeper.record_of(session.id)
        if record is None or session.copy_of is None or not record.is_copy:
            raise GitProblem(words.NOT_OFFERED)
        if await self._is_blocked_by_group(session.id):
            raise GitProblem(words.GROUP_PART_STILL_IN_GROUP)
        if self._entry(session.id) is not None or record.resolving_clash:
            raise GitProblem(words.NOT_OFFERED)
        if len(record.repos) >= 2:
            return await self._keeper.multi.clean_up(session, always_trash=always_trash)
        facts = await self._keeper.look(session.id)
        if facts is None or not facts.is_in_main:
            raise GitProblem(words.NOT_OFFERED)
        root = record.root or record.folder
        if await git_work.holds_repositories(root):
            raise GitProblem(words.REPOSITORY_IN_COPY)
        project = record.project or session.copy_of
        await self._keeper.run_on_settled(
            session.id, project, root, landed_tip=facts.landed.tip or facts.tip
        )
        try:
            projects = self._keeper.projects
            programs = await (projects.running_strict([project]) if always_trash else projects.running([project]))
        except EngineProblem as exc:
            raise GitProblem(words.NOT_OFFERED) from exc
        if program := next((program for program in programs if program.session == session.id), None):
            raise GitProblem(words.still_runs_there(program.name, program.ports[0] if program.ports else None))
        await self._agent.closed()
        kept_ids: list[str] = []
        if self._agent.losses is not None:
            who = AGENT_NAMES.get(session.agent_id)
            kept_ids = await self._agent.losses.from_copy(
                session.id, root, project, who
            )
        try:
            removed = await git_work.remove_copy(
                root,
                has_landed=True, always_trash=always_trash,
                project_root=project,
                approved_layout=self._projects.of(project).approved_layout,
            )
        except BaseException:
            if self._agent.losses is not None and kept_ids:
                await self._agent.losses.drop(kept_ids)
            raise
        if removed is None:
            if self._agent.losses is not None and kept_ids:
                await self._agent.losses.drop(kept_ids)
            raise GitProblem(words.copy_stays(facts.target or "main"))
        in_trash = removed.in_trash or removed.only_there is not None
        if in_trash:
            record.trashed_at = utc_now()
        await git_work.forget_snapshots(session.copy_of, session.id)
        await self._agent.db.update_session(session.id, workspace_path=session.copy_of)
        await self._keeper.has_no_copy(session.id, session.copy_of, in_trash=in_trash)

    async def made_ready(self, session: SessionSummary) -> SessionSummary:
        """Before a new message. Work that changes again does not go into main, and work whose copy was
        taken away gets a new one. It is in the same place, so that an agent finds its conversation."""
        if self._keeper.checkpoints.is_restoring(session.workspace_path):
            raise GitProblem(words.RESTORE_IN_PROGRESS)
        # The resolver itself starts a run. Only a separate message supersedes it.
        if not any(b.resolving.get(session.id) is asyncio.current_task() for b in self._batches.values()):
            await self.stop(session.id)
        if (record := self._keeper.record_of(session.id)) and len(record.repos) >= 2:
            return await self._keeper.multi.recreate(session, record)
        if session.copy_of is None or session.is_in_copy:
            return session
        folder = await git_work.make_copy(session.copy_of, session.id)
        await self._keeper.setup_copy(session.copy_of, folder, session_id=session.id)
        await git_work.name_copy(folder, session.id, session.title)
        return await self._agent.db.update_session(session.id, workspace_path=folder) or session

    def _eligible_why(self, session: SessionSummary) -> Literal["checked", "no_checks"] | None:
        record = self._keeper.record_of(session.id)
        if (record is None or len(record.repos) >= 2 or any(record.excluded_parts.values())
                or self._keeper.is_paused(session.id) or not record.facts or not record.facts.tip
                or not record.facts.tree or not record.facts.landed.is_complete):
            return None
        if self.groups and self.groups.is_loaded and self.groups.blocks_session(session.id):
            return None
        work = self._keeper.work_for(self._agent.with_status(session))
        if work.next is None or work.next.do != "land":
            return None
        if work.checks is not None and work.checks.guard_blocked > 0:
            return None
        if work.why == "checked":
            return "checked"
        if work.why == "no_checks" and work.checks is not None and work.checks.state == "none":
            return "no_checks"
        return None

    def _project_records(self, canonical: str) -> dict[str, WorkRecord]:
        return {
            session_id: record
            for session_id, record in self._keeper.records.items()
            if record.project and os.path.realpath(record.project) == canonical
        }

    def _batch_for(self, project: str) -> _Batch | None:
        canonical = os.path.realpath(project)
        for known, batch in self._batches.items():
            if os.path.realpath(known) == canonical:
                return batch
        return None

    def _batch_by_id(self, batch_id: str | None) -> _Batch | None:
        if not batch_id:
            return None
        return next((batch for batch in self._batches.values() if batch.batch_id == batch_id), None)

    def _entry(self, session_id: str) -> _Entry | None:
        return next((entry for line in self._lines.values() for entry in line if entry.session_id == session_id), None)

    def _say_who_waits(self, project: str) -> None:
        before: _Entry | None = None
        for place, entry in enumerate(self._lines.get(project, ()), start=1):
            landing = entry.landing
            landing.place = place
            if before is not None:
                landing.step, landing.line = "wait", words.waits_for(self._keeper.live(before.session_id).title)
            if (batch := self._batch_by_id(entry.batch_id)) is not None:
                if (item := _item_of(batch, entry.session_id)) is not None and item.state in ("waiting", "active"):
                    item.step, item.line = landing.step, landing.line
            before = entry
            self._keeper.tell(entry.session_id)

    def _say(self, entry: _Entry, step: str, line: str) -> None:
        entry.landing.step, entry.landing.line = step, line
        if (batch := self._batch_by_id(entry.batch_id)) is not None:
            if (item := _item_of(batch, entry.session_id)) is not None:
                item.state = "active"
                item.step = step
                item.line = line
        self._keeper.tell(entry.session_id)

    def _finish(self, project: str, entry: _Entry) -> None:
        if entry.finished:
            return
        entry.finished = True
        line = self._lines.get(project)
        if line is not None and entry in line:
            line.remove(entry)
        self._keeper.live(entry.session_id).landing = None
        self._say_who_waits(project)
        self._keeper.tell(entry.session_id)

    async def _save_batch(self, batch: _Batch) -> None:
        async with batch.lock:
            batch.updated_at = utc_now()
            folders = {batch.project}
            for item in batch.items:
                if record := self._keeper.record_of(item.session_id):
                    folders.add(record.root or record.folder)
                elif session := await self._agent.db.get_session(item.session_id):
                    folders.add(session.workspace_path)
            values = await self._agent.nets.fresh_values(tuple(folders))

            def scrub(sid: str, value: str | None) -> str | None:
                if value is None:
                    return None
                return self._keeper._scrub_text(sid, str(values.out_of(value)))

            reason = scrub("", batch.reason)
            serialized_items = [
                {
                    "session_id": item.session_id,
                    "title": scrub(item.session_id, item.title),
                    "state": item.state,
                    "step": item.step,
                    "line": scrub(item.session_id, item.line),
                    "parent_branch": scrub(item.session_id, item.parent_branch),
                    "resolve_round": item.resolve_round,
                    "error": scrub(item.session_id, item.error),
                }
                for item in batch.items
            ]
            payload = {"reason": reason, "items": serialized_items}
            await self._agent.db.save_merge_batch(
                batch.batch_id,
                batch.project,
                batch.target,
                batch.auto_resolve,
                batch.state,
                json.dumps(payload),
                batch.updated_at,
            )

    def _has_entries_for_batch(self, batch_id: str) -> bool:
        return any(entry.batch_id == batch_id for line in self._lines.values() for entry in line)

    async def _maybe_finish_batch(self, batch: _Batch) -> None:
        if batch.state != "running":
            return
        if batch.resolving or self._has_entries_for_batch(batch.batch_id):
            return
        if any(item.state in ("waiting", "active", "resolving") for item in batch.items):
            return
        batch.state = "done"
        await self._save_batch(batch)

    async def _go(self, project: str, entry: _Entry, message: str) -> None:
        record = self._keeper.record_of(entry.session_id)
        if record is None:
            self._finish(project, entry)
            if batch := self._batch_by_id(entry.batch_id):
                await self._halt_batch(batch, entry.session_id, words.NOT_OFFERED, "failed")
            return
        entry.started = True
        auto_resolve: _AutoResolve | None = None
        batch = self._batch_by_id(entry.batch_id)
        try:
            if entry.stopped or (batch is not None and (batch.cancelled or batch.state != "running")):
                return
            async with self._turn_lock(project):
                if entry.stopped or (batch is not None and (batch.cancelled or batch.state != "running")):
                    return
                if self._keeper.checkpoints.is_restoring(project):
                    raise _NotLanded(words.RESTORE_IN_PROGRESS)
                if self._keeper.is_paused(entry.session_id):
                    raise _NotLanded(words.NOT_OFFERED)
                if batch:
                    await self._agent.nets.begin(entry.session_id, record.folder, project)
                    message = self._keeper._scrub_text(entry.session_id, message)
                auto_resolve = await self._land(project, entry, record, message)
                if (batch and batch.state == "running" and auto_resolve is None and not record.is_in_main
                        and not entry.stopped):
                    reason = (words.main_changed_same_lines(batch.target, record.facts.clash)
                              if record.facts and record.facts.clash else words.BATCH_UNPROVEN)
                    await self._halt_batch(batch, entry.session_id, reason, "clash" if record.facts and record.facts.clash else "failed")
                if auto_resolve is None:
                    record.landing_pending = False
        except git_merge.Clash:
            # Main has moved on after the last look, so the next one sees it.
            await self._keeper.look(entry.session_id, update_read_first=False)
            self._keeper.is_news(entry.session_id)
            record.landing_pending = False
        except (_NotLanded, GitProblem) as exc:
            logger.info("Merge stopped for %s (%s)", entry.session_id, type(exc).__name__)
            record.failed_landing(_reason(exc), lambda text: self._keeper._scrub_text(entry.session_id, text))
            if batch and batch.state == "running" and (entry.landing.step == "prove" or
                    any(i.session_id != entry.session_id and i.state in ("waiting", "resolving") for i in batch.items)):
                await self._halt_batch(batch, entry.session_id, record.not_landed, "failed")
            await self._keeper.look(entry.session_id, update_read_first=False)
            self._keeper.is_news(entry.session_id)
            record.landing_pending = False
        except Exception:
            if batch and batch.state == "running":
                await self._halt_batch(batch, entry.session_id, words.LANDING_INTERRUPTED, "failed")
            raise
        except asyncio.CancelledError:
            if entry.stopped and batch is not None and self._keeper.record_of(entry.session_id) is record:
                record.resolving_clash = False
                record.batch_id = None
                record.landing_pending = False
                if item := _item_of(batch, entry.session_id):
                    item.state = "cancelled"
                if batch.state != "halted" and entry.landing.step != "wait":
                    await self._keeper.look(entry.session_id)
            raise
        finally:
            if auto_resolve is not None and not entry.stopped and not auto_resolve.batch.cancelled and auto_resolve.batch.state == "running":
                # Detach `_Entry` and clear `live.landing` after releasing `_turns[project]`.
                self._finish(project, entry)
                task = self._keeper.in_background(
                    self._resolve_clash(
                        project,
                        auto_resolve.batch,
                        auto_resolve.session_id,
                        auto_resolve.branch,
                        auto_resolve.paths,
                        auto_resolve.round_number,
                    )
                )
                auto_resolve.batch.resolving[auto_resolve.session_id] = task
                task.add_done_callback(lambda done: self._resolver_ended(auto_resolve.batch, entry.session_id, done))
            else:
                if auto_resolve is not None:
                    record.resolving_clash = False
                    record.landing_pending = False
                if entry.stopped:
                    record.landing_pending = False
                try:
                    if batch:
                        await self._settle_batch_entry(batch, entry, record)
                    if not record.landing_pending:
                        await self._keeper.save(entry.session_id)
                finally:
                    self._finish(project, entry)
                    if batch:
                        await self._maybe_finish_batch(batch)

    def _resolver_ended(self, batch: _Batch, sid: str, task: asyncio.Task[None]) -> None:
        # Cancellation before the coroutine starts never enters its finally block.
        if batch.resolving.get(sid) is not task:
            return
        del batch.resolving[sid]
        if item := _item_of(batch, sid):
            item.state = "cancelled"
        if (record := self._keeper.record_of(sid)) and record.batch_id == batch.batch_id:
            record.resolving_clash = False
            record.batch_id = None
            self._keeper.in_background(self._keeper.save(sid))
        self._keeper.in_background(self._maybe_finish_batch(batch))

    async def _settle_batch_entry(self, batch: _Batch, entry: _Entry, record: WorkRecord) -> None:
        item = _item_of(batch, entry.session_id)
        if batch.state == "halted" and not record.is_in_main:
            record.batch_id = None
            record.resolving_clash = False
            await self._save_batch(batch)
            return
        facts = record.facts
        if facts is not None and facts.is_in_main:
            if item is not None:
                item.state = "landed"
                item.step = "done"
                item.line = (
                    words.all_in_main(facts.landed.lines, facts.target)
                    if facts.landed.is_complete
                    else words.merged_and_looks(facts.target)
                )
            record.batch_id = None
            record.resolving_clash = False
            record.resolve_round, record.resolve_idle, record.resolve_best, record.resolve_seen = 0, 0, 0, []
            await self._save_batch(batch)
            return
        if entry.stopped or batch.cancelled:
            if item is not None:
                item.state = "cancelled"
            record.batch_id = None
            record.resolving_clash = False
            await self._save_batch(batch)
            return
        if item is not None:
            item.state = "failed"
            if facts is not None and facts.clash:
                item.step = "clash"
                item.line = words.main_changed_same_lines(facts.target, facts.clash)
            else:
                item.step = "failed"
                item.line = record.not_landed or ""
                item.error = record.not_landed
        record.batch_id = None
        record.resolving_clash = False
        await self._save_batch(batch)

    async def _land(
        self, project: str, entry: _Entry, record: WorkRecord, message: str
    ) -> _AutoResolve | None:
        id, root = entry.session_id, record.root or record.folder
        branch = "main"

        def abort_if_excluded() -> dict[str, list[str]]:
            excluded = {path: list(ids) for path, ids in record.excluded_parts.items() if ids}
            if excluded:
                total = sum(len(ids) for ids in excluded.values())
                raise _NotLanded(words.part_excluded_reason(total, list(excluded)))
            return excluded

        project_cfg = self._projects.of(project)
        committed_sha: str | None = None
        pre_take_in_tip: str | None = None
        fetched_branch: str | None = None
        remote_tip: str | None = None
        batch = self._batch_by_id(entry.batch_id)
        for _ in range(_TRIES):
            facts = await self._look(id, update_read_first=False)
            if batch and (facts.target != batch.target or facts.is_on_target):
                raise _NotLanded(words.BATCH_TARGET_CHANGED)
            branch = facts.target or branch
            if fetched_branch is None and project_cfg.fetch_before_merge:
                fetched_branch = branch
                remote_tip = await git_work.fetch_target(root, branch)
                if remote_tip:
                    facts = await self._look(id)
                    branch = facts.target or branch
            if fetched_branch and fetched_branch != branch:
                raise _NotLanded(words.SURE_MOVED)
            if remote_tip:
                if not facts.target_tip:
                    raise _NotLanded(words.COULD_NOT_LOOK)
                code, _, _ = await git_run.run(
                    ["git", "merge-base", "--is-ancestor", remote_tip, facts.target_tip], root
                )
                if code:
                    raise _NotLanded(words.UPDATE_FROM_REMOTE if code == 1 else words.COULD_NOT_LOOK)
            compared_target = facts.target_tip
            abort_if_excluded()
            if entry.destination and (facts.target, facts.target_tip) != entry.destination:
                raise _NotLanded(words.SURE_MOVED)
            if (batch and (facts.target != batch.target or facts.is_on_target) or
                    entry.approved and (facts.tip, facts.tree) != entry.approved):
                raise _NotLanded(words.BATCH_FILES_CHANGED)
            if record.undo_solve:
                raise _NotLanded(words.SOLVE_WAITING)
            if facts.clash:
                # Also a merge that is under way here. Committing it now would take both sides for decided.
                if auto := await self._maybe_auto_resolve(project, entry, record, branch, list(facts.clash)):
                    return auto
                self._keeper.is_news(id)
                return None
            if not facts.open_files:
                await git_work.check_repositories(root, None if record.is_copy else record.touched)
            if facts.open_files:
                excluded = abort_if_excluded()
                self._say(entry, "commit", words.commits_files(facts.open_files))
                commit_kwargs: dict[str, Any] = {
                    "only": None if record.is_copy else record.touched,
                    "excluded_parts": excluded,
                }
                if project_cfg.strip_agent_names:
                    commit_kwargs["strip_agent_names"] = True
                commit_kwargs.update(await self._keeper.git_options(id, root, git_work.COMMIT_HOOKS))
                if entry.approved:
                    current = await self._look(id)
                    if (current.tip, current.tree) != entry.approved:
                        raise _NotLanded(words.BATCH_FILES_CHANGED)
                abort_if_excluded()
                try:
                    committed_sha = await git_work.commit(root, message, **commit_kwargs)
                except git_work.NothingToCommit:
                    pass
                facts = await self._look(id)
            if entry.destination and (facts.target, facts.target_tip) != entry.destination:
                raise _NotLanded(words.SURE_MOVED)
            if (batch or entry.destination) and (facts.open_files or (entry.approved and facts.tree != entry.approved[1])):
                raise _NotLanded(words.BATCH_FILES_CHANGED)
            self._say(entry, "compare", words.compares_with(branch))
            abort_if_excluded()
            if facts.clash:
                if auto := await self._maybe_auto_resolve(project, entry, record, branch, list(facts.clash)):
                    return auto
                self._keeper.is_news(id)
                return None
            if facts.is_in_main or not facts.files:
                self._keeper.is_news(id)
                return None
            if facts.behind:
                if committed_sha is None and pre_take_in_tip is None and facts.tip:
                    pre_take_in_tip = facts.tip
                self._say(entry, "take_in", words.takes_in(facts.behind, branch))
                take_kwargs = await self._keeper.git_options(id, root, git_merge._ALL_MERGE_HOOKS)
                try:
                    async def remember(places: list[SolvedPlace]) -> None:
                        record.pending_solve = places
                        await self._keeper.save(id, required=record)

                    if record.is_copy:
                        take_kwargs.update(remember=remember, blocked=[s.path for s in record.taken_back])
                    await git_merge.take_in(root, branch, **take_kwargs)
                except git_merge.Moved:
                    continue
                except git_merge.Clash as clash:
                    if auto := await self._maybe_auto_resolve(project, entry, record, branch, clash.files):
                        return auto
                    raise
                facts = await self._look(id)
            if entry.destination and (facts.target, facts.target_tip) != entry.destination:
                raise _NotLanded(words.SURE_MOVED)
            if batch:
                if facts.open_files or facts.target != batch.target or facts.is_on_target:
                    raise _NotLanded(words.BATCH_FILES_CHANGED)
                entry.approved = facts.tip, facts.tree
            if remote_tip and facts.target_tip != compared_target:
                continue
            if facts.behind or facts.open_files or facts.target != branch:
                continue
            if facts.target_tip and facts.tip:
                await git_work.refuse_keys_in(root, facts.target_tip, facts.tip)
            checked = await self._checked(entry, facts)
            if checked is None:
                if record.pending_solve and record.pending_solve[0].commit == facts.tip:
                    record.undo_solve = True
                    await self._keeper.save(id)
                    await self._look(id)
                if batch:
                    await self._halt_batch(batch, id, words.BATCH_CHECK_FAILED, "check")
                return None
            if checked.tree != facts.tree or checked.tip != facts.tip:
                if record.pending_solve:
                    # A check or a person wrote more. Never commit it on the next pass.
                    record.undo_solve = True
                    await self._keeper.save(id)
                    raise _NotLanded(words.SOLVE_WAITING)
                continue  # Someone has changed files in the meantime.
            if not checked.tip or not facts.target_tip:
                raise _NotLanded(words.COULD_NOT_LOOK)
            abort_if_excluded()
            place = await self._worktree_on(project, branch)
            put_kwargs = await self._keeper.git_options(id, place, git_work.MERGE_HOOKS) if place else {}
            self._say(entry, "merge", words.merges_into(branch))
            try:
                merge = await git_merge.put_into(root, branch, facts.target_tip, checked.tip, **put_kwargs)
            except git_merge.Moved:
                continue
            except git_merge.Clash as clash:
                if auto := await self._maybe_auto_resolve(project, entry, record, branch, clash.files):
                    return auto
                raise
            # Without a receipt we can still prove the landing, but cannot offer Undo.
            record.single_landing = SingleLanding(
                id=uuid.uuid4().hex, branch=branch, before=facts.target_tip, merge=merge, source=checked.tip
            ) if merge else None
            await self._keeper.save(id)
            # Record origins on the branch commit.
            land_sha = committed_sha or pre_take_in_tip or checked.tip
            await self._record_origin_landed(id, land_sha, _checks_payload(checked, project_cfg.checks), project, root)
            self._say(entry, "prove", words.looks_for_every_line(branch))
            after = await self._look(id)
            self._keeper.is_news(id)
            if after.landed.state == "lost" and batch:
                await self._halt_batch(batch, id, words.batch_halted_lost(max(1, after.landed.missing), branch), "prove")
            elif batch and not after.is_in_main:
                await self._halt_batch(batch, id, words.BATCH_UNPROVEN, "prove")
            return None
        raise _NotLanded(words.kept_moving(branch))

    async def _record_origin_landed(
        self,
        session_id: str,
        commit_sha: str,
        checks_payload: dict[str, Any] | None,
        project: str,
        root: str,
    ) -> None:
        origins = self._origins()
        if origins is None or not commit_sha:
            return
        try:
            await origins.landed(session_id, commit_sha, checks_payload, project=project, folder=root)
        except Exception as exc:
            logger.warning("Could not record landed line origin for %s: %s", session_id, type(exc).__name__)

    async def _halt_batch(self, batch: _Batch, failed: str, reason: str, step: str) -> None:
        # Stop the rest before yielding the project lock. A merge already writing must finish.
        batch.state, batch.cancelled, batch.reason = "halted", True, reason
        cancelled: list[str] = []
        for item in batch.items:
            sid = item.session_id
            if sid == failed:
                item.state, item.step, item.line, item.error = "failed", step, reason, reason
            elif item.state in ("waiting", "active", "resolving"):
                entry = self._entry(sid)
                if entry and entry.landing.step in GOES_TO_ITS_END:
                    continue
                item.state, item.step, item.line = "cancelled", "cancelled", words.BATCH_NOT_MERGED
                cancelled.append(sid)
                self.drop(sid)
                if entry and entry.landing.step == "wait":
                    self._finish(batch.project, entry)
            else:
                continue
            if (record := self._keeper.record_of(sid)) is not None:
                record.batch_id = None
                record.resolving_clash = record.landing_pending = False
        for sid in cancelled:
            await self._keeper.save(sid)
        await self._save_batch(batch)

    async def _maybe_auto_resolve(
        self,
        project: str,
        entry: _Entry,
        record: WorkRecord,
        branch: str,
        paths: list[str],
    ) -> _AutoResolve | None:
        batch = self._batch_by_id(entry.batch_id)
        if (
            entry.stopped
            or batch is None
            or not batch.auto_resolve
            or batch.cancelled
            or batch.state != "running"
            or any(record.excluded_parts.values())
        ):
            return None
        session = await self._agent.db.get_session(entry.session_id)
        if session is None or session.agent_mode in ("ask", "plan"):
            return None
        state = await self._clash_state(session, record, paths)
        if state is None:
            return None
        disputed, mark, count = state
        # On as long as there are fewer places, or others because the target has moved on.
        is_news = mark not in record.resolve_seen or count < record.resolve_best
        idle = 0 if record.resolve_round == 0 or is_news else record.resolve_idle + 1
        if idle >= IDLE_ROUNDS:
            return None
        if entry.stopped or batch.cancelled or batch.state != "running":
            return None
        item = _item_of(batch, entry.session_id)
        if item is None:
            return None
        prev_progress = (record.resolve_idle, record.resolve_best, record.resolve_seen)
        prev_round, prev_resolving, prev_pending = (
            record.resolve_round,
            record.resolving_clash,
            record.landing_pending,
        )
        prev_item = (item.state, item.step, item.line, item.resolve_round)
        next_round = record.resolve_round + 1
        record.resolve_round = next_round
        record.resolve_idle = idle
        record.resolve_best = count if next_round == 1 else min(record.resolve_best, count)
        record.resolve_seen = [*record.resolve_seen[-49:], mark]
        record.resolving_clash = True
        record.landing_pending = False
        item.state = "resolving"
        item.step = "resolve"
        item.line = words.resolving_clash(next_round)
        item.resolve_round = next_round
        try:
            await self._save_batch(batch)
            await self._keeper.save(entry.session_id)
        except BaseException:
            record.resolve_round = prev_round
            record.resolve_idle, record.resolve_best, record.resolve_seen = prev_progress
            record.resolving_clash = prev_resolving
            record.landing_pending = prev_pending
            item.state, item.step, item.line, item.resolve_round = prev_item
            raise
        disputed_paths = sorted({*paths, *disputed})
        return _AutoResolve(
            batch=batch,
            session_id=entry.session_id,
            branch=branch,
            paths=disputed_paths,
            round_number=next_round,
        )

    async def _clash_state(
        self, session: SessionSummary, record: WorkRecord, paths: list[str]
    ) -> tuple[list[str], str, int] | None:
        """The files that clash, a mark for what the target wants in them, and in how many places.
        `None` when there is nothing here that an agent can bring together."""
        root = record.root or record.folder
        try:
            if await git_merge.is_merging(root):
                # A try that did not get through. Both sides still stand in the files.
                files = sorted(await git_merge.with_marks(root, [path for path, _ in await git_merge.unmerged(root)]))
                target = "MERGE_HEAD"
                count = 0
                for name in files:
                    with open(os.path.join(root, name), "rb") as known:
                        count += sum(line.startswith(b"<<<<<<< ") for line in known)
            else:
                places = await self._keeper.clashes.places(session, None)
                if places.whole_files:
                    return None
                files = sorted({place.path for place in places.places})
                target = (record.facts.target if record.facts is not None else None) or "HEAD"
                count = len(places.places)
            if not files:
                return None
            theirs = [await git_run.ask(root, "rev-parse", f"{target}:{name}") for name in files]
        except (GitProblem, OSError):
            return None
        mark = hashlib.sha256(json.dumps([files, theirs]).encode("utf-8", "replace")).hexdigest()[:16]
        return files, mark, max(count, len(files))

    async def _resolve_clash(
        self,
        project: str,
        batch: _Batch,
        session_id: str,
        branch: str,
        paths: list[str],
        round_number: int,
    ) -> None:
        record = self._keeper.record_of(session_id)
        item = _item_of(batch, session_id)
        if record is None or item is None:
            return
        root = record.root or record.folder
        current_task = asyncio.current_task()
        reenqueued = False
        fix_invoked = False
        started_agent = False
        started_checks = False
        try:
            if batch.cancelled or batch.state != "running" or self._keeper.is_paused(session_id):
                await self._abort_resolve(batch, item, session_id, record, cancelled=True)
                return
            excluded = {path: list(ids) for path, ids in record.excluded_parts.items() if ids}
            if excluded:
                total = sum(len(ids) for ids in excluded.values())
                await self._abort_resolve(
                    batch,
                    item,
                    session_id,
                    record,
                    cancelled=False,
                    error=words.part_excluded_reason(total, list(excluded)),
                )
                return
            taint_sources: list[str] = []
            goals = await self._gather_goals(
                project, batch, session_id, branch, paths, taint_sources=taint_sources
            )
            if batch.cancelled or batch.state != "running" or self._keeper.is_paused(session_id):
                await self._abort_resolve(batch, item, session_id, record, cancelled=True)
                return
            session = await self._agent.db.get_session(session_id)
            if session is None or session.agent_mode in ("ask", "plan"):
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            if taint_sources:
                for source in taint_sources:
                    await self._keeper.taint(session_id, source)
                if batch.cancelled or batch.state != "running" or self._keeper.is_paused(session_id):
                    await self._abort_resolve(batch, item, session_id, record, cancelled=True)
                    return
            asked = Asked(do="fix_clash", branch=branch)
            fix_invoked = True
            try:
                with self._keeper.sending(session_id, asked) as send:
                    if goals:
                        await self._keeper.clashes.fix(session, goals=goals)
                    else:
                        await self._keeper.clashes.fix(session)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.info("Auto-resolve clash failed for %s (%s)", session_id, type(exc).__name__)
                await self._abort_resolve(
                    batch, item, session_id, record, cancelled=False, error=_reason(exc)
                )
                return
            if send.failed and not send.started:
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            started_agent = send.started or self._agent.is_running(session_id)
            if started_agent:
                await self._wait_resolve_settled(session_id, batch)
            if batch.cancelled or batch.state != "running" or self._keeper.is_paused(session_id):
                await self._stop_resolve_work(
                    session_id,
                    stop_agent=started_agent or (fix_invoked and self._agent.is_running(session_id)),
                    stop_checks=started_checks or self._keeper.live(session_id).checking is not None,
                )
                await self._abort_resolve(batch, item, session_id, record, cancelled=True)
                return
            if self._keeper.record_of(session_id) is not record:
                return
            fresh = await self._agent.db.get_session(session_id)
            if fresh is None:
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            if send.started and (fresh.last_run is None or fresh.last_run.outcome != "completed"):
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            if any(record.excluded_parts.values()):
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            if await git_merge.is_merging(root):
                project_cfg = self._projects.of(project)
                conclude_kwargs = {"approved_hooks": project_cfg.approved_hooks} if project_cfg.approved_hooks else {}
                try:
                    concluded = await git_merge.conclude_merge(
                        root, None if record.is_copy else record.touched, **conclude_kwargs
                    )
                except GitProblem as exc:
                    await self._abort_resolve(
                        batch, item, session_id, record, cancelled=False, error=_reason(exc)
                    )
                    return
                if (not concluded or await git_merge.is_merging(root)) and not started_agent:
                    await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                    return
            facts = await self._keeper.look(session_id, run_guard=True)
            if facts is None or not facts.is_repo:
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            is_open = await git_merge.is_merging(root)
            if is_open and not facts.clash:
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            if not is_open and (facts.is_in_main or not facts.files):
                record.resolving_clash = False
                record.batch_id = None
                item.state = "landed" if facts.is_in_main else "failed"
                item.step = "done" if facts.is_in_main else "failed"
                item.line = words.all_in_main(facts.landed.lines, facts.target) if facts.is_in_main else ""
                await self._keeper.save(session_id)
                await self._save_batch(batch)
                self._keeper.tell(session_id)
                return
            if facts.target != batch.target or facts.is_on_target:
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            if not is_open:
                chosen = self._projects.of(project).checks
                results = {result.check: result for result in facts.results}
                if chosen and any(check.id in results and results[check.id].state != "passed" for check in chosen):
                    await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                    return
                if left := [check for check in chosen if check.id not in results]:
                    started_checks = True
                    await self._keeper.checker.run(fresh, left)
                    if batch.cancelled or batch.state != "running" or self._keeper.is_paused(session_id):
                        await self._stop_resolve_work(
                            session_id,
                            stop_agent=started_agent or (fix_invoked and self._agent.is_running(session_id)),
                            stop_checks=started_checks or self._keeper.live(session_id).checking is not None,
                        )
                        await self._abort_resolve(batch, item, session_id, record, cancelled=True)
                        return
                    facts = await self._keeper.look(session_id, run_guard=True)
                    if facts is None or not facts.is_repo:
                        await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                        return
                    results = {result.check: result for result in facts.results}
                    if any(check.id not in results or results[check.id].state != "passed" for check in chosen):
                        await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                        return
            if active_guard_findings(record):
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            if facts.clash and not started_agent:
                await self._abort_resolve(batch, item, session_id, record, cancelled=False)
                return
            if batch.cancelled or batch.state != "running" or self._keeper.is_paused(session_id):
                await self._stop_resolve_work(
                    session_id,
                    stop_agent=started_agent or (fix_invoked and self._agent.is_running(session_id)),
                    stop_checks=started_checks or self._keeper.live(session_id).checking is not None,
                )
                await self._abort_resolve(batch, item, session_id, record, cancelled=True)
                return
            if self._entry(session_id) is not None or self._keeper.record_of(session_id) is not record:
                return
            # Re-enqueue at the tail only after conclude() and checks pass.
            if batch.resolving.get(session_id) is current_task:
                batch.resolving.pop(session_id, None)
            entry = _Entry(
                session_id,
                WorkLanding(step="compare", line=words.compares_with(batch.target), at=utc_now()),
                batch_id=batch.batch_id,
                approved=(facts.tip, facts.tree),
            )
            self._lines.setdefault(project, []).append(entry)
            self._keeper.live(session_id).landing = entry.landing
            record.resolving_clash = False
            record.landing_pending = True
            record.not_landed = None
            record.landing_reason = None
            item.state = "waiting"
            item.step = entry.landing.step
            item.line = entry.landing.line
            try:
                await self._keeper.save(session_id)
                await self._save_batch(batch)
            except asyncio.CancelledError:
                record.resolving_clash = False
                record.batch_id = None
                record.landing_pending = False
                item.state = "cancelled"
                self._finish(project, entry)
                raise
            except Exception as exc:
                logger.warning(
                    "Could not re-enqueue %s after clash resolution: %s",
                    session_id,
                    type(exc).__name__,
                )
                reason = _reason(exc)
                record.resolving_clash = False
                record.batch_id = None
                record.landing_pending = False
                record.failed_landing(reason, lambda text: self._keeper._scrub_text(session_id, text))
                item.state = "cancelled" if batch.cancelled else "failed"
                if item.state == "failed":
                    item.step = "failed"
                    item.line = reason
                    item.error = reason
                self._finish(project, entry)
                try:
                    await self._keeper.save(session_id)
                except Exception as save_exc:
                    logger.warning(
                        "Could not save record for %s after re-enqueue failure: %s",
                        session_id,
                        type(save_exc).__name__,
                    )
                try:
                    await self._save_batch(batch)
                except Exception as save_exc:
                    logger.warning(
                        "Could not save batch %s after re-enqueue failure: %s",
                        batch.batch_id,
                        type(save_exc).__name__,
                    )
                self._keeper.tell(session_id)
                return
            self._say_who_waits(project)
            entry.task = self._keeper.in_background(self._go(project, entry, fresh.title))
            reenqueued = True
        except asyncio.CancelledError:
            if not reenqueued:
                await self._stop_resolve_work(
                    session_id,
                    stop_agent=started_agent or (fix_invoked and self._agent.is_running(session_id)),
                    stop_checks=started_checks or self._keeper.live(session_id).checking is not None,
                )
                if self._keeper.record_of(session_id) is record:
                    await self._abort_resolve(batch, item, session_id, record, cancelled=True)
            raise
        except Exception:
            if batch.state == "running":
                await self._halt_batch(batch, session_id, words.LANDING_INTERRUPTED, "failed")
            raise
        finally:
            if batch.resolving.get(session_id) is current_task:
                batch.resolving.pop(session_id, None)
            if not reenqueued:
                await self._maybe_finish_batch(batch)

    async def _stop_resolve_work(
        self, session_id: str, *, stop_agent: bool, stop_checks: bool
    ) -> None:
        if stop_agent:
            try:
                await self._agent.stop(session_id)
            except Exception as exc:
                logger.warning("Could not stop agent for %s: %s", session_id, type(exc).__name__)
        if stop_checks:
            try:
                await self._keeper.checker.stop(session_id)
            except Exception as exc:
                logger.warning("Could not stop checks for %s: %s", session_id, type(exc).__name__)

    async def _wait_resolve_settled(self, session_id: str, batch: _Batch) -> None:
        while True:
            if batch.cancelled or batch.state != "running":
                return
            live = self._keeper.live(session_id)
            if not self._agent.is_running(session_id) and live.checking is None:
                await asyncio.sleep(0.05)
                if not self._agent.is_running(session_id) and live.checking is None and not live.is_looking:
                    return
            await asyncio.sleep(0.05)

    async def _abort_resolve(
        self,
        batch: _Batch,
        item: _BatchItem,
        session_id: str,
        record: WorkRecord,
        *,
        cancelled: bool,
        error: str | None = None,
    ) -> None:
        record.resolving_clash = False
        record.batch_id = None
        record.landing_pending = False
        if error is not None:
            record.failed_landing(error, lambda text: self._keeper._scrub_text(session_id, text))
            error = record.not_landed
        item.state = "cancelled" if cancelled else "failed"
        if error is not None:
            item.error = error
            item.line = error
        if not cancelled and batch.state == "running":
            reason = error or (words.main_changed_same_lines(batch.target, record.facts.clash)
                               if record.facts and record.facts.clash else words.BATCH_CHECK_FAILED)
            await self._halt_batch(batch, session_id, reason, "failed")
        self._keeper.is_news(session_id)
        await self._keeper.look(session_id)
        if error is None and record.facts is not None and record.facts.clash:
            item.step = "clash"
            item.line = words.main_changed_same_lines(record.facts.target, record.facts.clash)
        await self._keeper.save(session_id)
        await self._save_batch(batch)
        self._keeper.tell(session_id)

    async def _gather_goals(
        self,
        project: str,
        batch: _Batch,
        session_id: str,
        branch: str,
        paths: list[str],
        *,
        taint_sources: list[str] | None = None,
    ) -> list[str]:
        record = self._keeper.record_of(session_id)
        if record is None:
            return []
        root = record.root or record.folder
        matched_shas: set[str] = set()
        if paths and os.path.isdir(root):
            told = await ask(
                root,
                "--literal-pathspecs",
                "log",
                "-m",
                "--first-parent",
                "--format=%H %P",
                f"HEAD..{branch}",
                "--",
                *paths,
            )
            for line in (told or "").splitlines():
                parts = line.split()
                if parts:
                    matched_shas.add(parts[0])
                    # Exclude first parent so the shared base commit is never blamed for a clash.
                    matched_shas.update(parts[2:])
        records = self._project_records(os.path.realpath(project))
        other_ids: list[str] = []
        candidates: list[str] = []
        for item in batch.items:
            if item.session_id != session_id and item.state == "landed":
                candidates.append(item.session_id)
        for other_id in records:
            if other_id != session_id and other_id not in candidates:
                candidates.append(other_id)
        if matched_shas:
            for other_id in candidates:
                other_rec = records.get(other_id)
                if other_rec is None:
                    continue
                facts = other_rec.facts
                shas = {
                    sha
                    for sha in (
                        other_rec.proven,
                        facts.landed.tip if facts is not None else None,
                        facts.tip if facts is not None and not facts.is_on_target else None,
                    )
                    if sha
                }
                if shas & matched_shas:
                    other_ids.append(other_id)
        goal_ids = [session_id, *other_ids][:_MAX_GOALS]
        goals: list[str] = []
        for gid in goal_ids:
            formatted = await self._goal_line_for(gid, session_id)
            if formatted:
                goals.append(formatted)
                if gid != session_id and taint_sources is not None:
                    source_rec = records.get(gid)
                    if source_rec is not None and source_rec.tainted_by:
                        for source in source_rec.tainted_by:
                            if source not in taint_sources:
                                taint_sources.append(source)
        return goals

    async def _goal_line_for(self, source_id: str, target_id: str) -> str | None:
        session = await self._agent.db.get_session(source_id)
        record = self._keeper.record_of(source_id)
        if session is None:
            return None
        raw_goal = ""
        if record is not None and record.agreed is not None and record.agreed.goal.strip():
            raw_goal = record.agreed.goal.strip()
        else:
            raw_goal = await self._agent.db.first_user_text(source_id, typed_only=True)
        if not raw_goal:
            raw_goal = session.title
        if not raw_goal:
            return None
        # Refresh both source and target secret nets because Nets._of is in-memory and db skips user messages.
        await self._begin_net_for(source_id, session, record)
        if target_id != source_id:
            target_session = await self._agent.db.get_session(target_id)
            target_record = self._keeper.record_of(target_id)
            if target_session is not None:
                await self._begin_net_for(target_id, target_session, target_record)
        title = self._scrub_for_pair(session.title, source_id, target_id)
        goal = self._scrub_for_pair(raw_goal, source_id, target_id)
        if len(goal) > _MAX_GOAL_CHARS:
            goal = goal[: _MAX_GOAL_CHARS - 1].rstrip() + "…"
        if not goal:
            return None
        return words.clash_goal(title, goal)

    async def _begin_net_for(
        self, session_id: str, session: SessionSummary, record: WorkRecord | None
    ) -> None:
        candidates = (session.workspace_path, session.copy_of, record.project if record else None)
        folders = tuple(dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder)))
        if folders:
            await self._agent.nets.begin(session_id, *folders)

    def _scrub_for_pair(self, text: str, source_id: str, target_id: str) -> str:
        cleaned = str(self._agent.nets.out_of(source_id, text))
        if target_id != source_id:
            cleaned = str(self._agent.nets.out_of(target_id, cleaned))
        return without_secrets(cleaned).strip()

    async def _look(self, session_id: str, *, update_read_first: bool = True) -> Facts:
        facts = await self._keeper.look(session_id, update_read_first=update_read_first)
        if facts is None or not facts.is_repo:
            raise _NotLanded(words.COULD_NOT_LOOK)
        return facts

    async def _checked(self, entry: _Entry, facts: Facts) -> Facts | None:
        """Once every chosen check has passed for exactly these files. `None` when one has failed,
        which is a state of its own."""
        self._keeper.live(entry.session_id).auto_fix_eligible = False
        session = await self._agent.db.get_session(entry.session_id)
        assert session is not None
        chosen = self._projects.of(self._keeper.project_of(session)).checks
        known = {result.check: result for result in facts.results}
        if left := [check for check in chosen if check.id not in known]:
            self._say(entry, "check", words.runs_checks(left[0].name, len(left) - 1))
            before = facts.tree
            await self._keeper.checker.run(session, left)
            facts = await self._look(entry.session_id)
            if facts.tree != before:
                return facts
        results = {result.check: result for result in facts.results}
        if any(check.id in results and results[check.id].state != "passed" for check in chosen):
            self._keeper.is_news(entry.session_id)
            return None
        for check in chosen:
            if check.id not in results:
                raise _NotLanded(words.said_nothing(check.name))
        if facts.tree:
            findings = await self._keeper.checker.guard(session, facts.tree, facts=facts)
            if findings is None:
                raise _NotLanded(words.COULD_NOT_LOOK)
            if any(finding.clear for finding in findings):
                self._keeper.is_news(entry.session_id)
                return None
            if findings and tuple(f.id for f in findings) != entry.reviewed:
                raise _NotLanded(words.TEST_REVIEW)
        return facts


async def _cleanup_temp_worktree(
    canonical: str, temp_dir: tempfile.TemporaryDirectory[str]
) -> None:
    """Force-removes a call-owned temporary worktree, shielding cleanup from cancellation."""
    temp_path = os.path.join(temp_dir.name, "tree")

    async def _clean() -> None:
        removed = await git_run.ask(canonical, "worktree", "remove", "--force", temp_path)
        temp_dir.cleanup()
        if removed is None:
            await git_run.ask(canonical, "worktree", "prune")

    task = asyncio.create_task(_clean())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
            if task.done():
                break
    if cancelled:
        raise asyncio.CancelledError


def _shown_round(number: int) -> int:
    """Older apps write "of 2" behind the number, so it never says more than that. The line has the true one."""
    return min(2, number)


def _item_of(batch: _Batch, session_id: str) -> _BatchItem | None:
    return next((item for item in batch.items if item.session_id == session_id), None)


def _batch_from_row(row: dict[str, Any], project: str) -> _Batch | None:
    try:
        parsed = json.loads(str(row.get("queue_json") or "[]"))
    except ValueError:
        return None
    if isinstance(parsed, dict):
        raw_items = parsed.get("items") or []
        reason = parsed.get("reason")
    elif isinstance(parsed, list):
        raw_items = parsed
        reason = None
    else:
        return None
    items: list[_BatchItem] = []
    for raw in raw_items:
        if not isinstance(raw, dict) or not raw.get("session_id"):
            continue
        state = str(raw.get("state") or "waiting")
        if state not in ("waiting", "active", "resolving", "landed", "failed", "cancelled"):
            state = "waiting"
        items.append(
            _BatchItem(
                session_id=str(raw["session_id"]),
                title=str(raw.get("title") or ""),
                state=state,  # type: ignore[arg-type]
                step=str(raw.get("step") or "wait"),
                line=str(raw.get("line") or ""),
                parent_branch=raw.get("parent_branch"),
                resolve_round=int(raw.get("resolve_round") or 0),
                error=raw.get("error"),
            )
        )
    raw_state = str(row.get("state") or "halted")
    state = raw_state if raw_state in ("running", "halted", "cancelled", "done") else "halted"
    return _Batch(
        batch_id=str(row["batch_id"]),
        project=project,
        target=str(row.get("target") or "main"),
        auto_resolve=bool(row.get("auto_resolve")),
        state=state,  # type: ignore[arg-type]
        reason=str(reason) if isinstance(reason, str) else None,
        items=items,
        updated_at=str(row.get("updated_at") or ""),
    )


def _parent_branches(records: dict[str, WorkRecord], target: str | None) -> dict[str, str]:
    tip_to_branch: dict[str, tuple[str, str]] = {}
    for session_id, record in records.items():
        facts = record.facts
        if facts is not None and facts.is_on_target and record.landed_branch:
            for sha in (record.proven, facts.landed.tip):
                if sha:
                    tip_to_branch.setdefault(sha, (session_id, record.landed_branch))
        if facts is None or not facts.is_repo or not facts.branch or facts.is_on_target:
            continue
        effective_target = target or facts.target
        if effective_target and facts.branch == effective_target:
            continue
        ignored = {sha for sha in (facts.base, facts.target_tip, record.start) if sha}
        if facts.commits > 0 and facts.tip and facts.tip not in ignored:
            tip_to_branch.setdefault(facts.tip, (session_id, facts.branch))
        for sha in (record.proven, facts.landed.tip):
            if sha and sha not in ignored:
                tip_to_branch.setdefault(sha, (session_id, facts.branch))
    parents: dict[str, str] = {}
    for session_id, record in records.items():
        facts = record.facts
        if facts is None or not facts.is_repo or facts.is_on_target:
            continue
        effective_target = target or facts.target
        if record.target and effective_target and record.target != effective_target:
            parents[session_id] = record.target
            continue
        for sha in (facts.base, record.start):
            if not sha:
                continue
            hit = tip_to_branch.get(sha)
            if hit is not None and hit[0] != session_id and hit[1] != facts.branch:
                parents[session_id] = hit[1]
                break
    return parents


async def _resolve_parent_branches(
    project: str,
    records: dict[str, WorkRecord],
    target: str | None,
) -> dict[str, str]:
    parents = _parent_branches(records, target)
    unresolved = [
        (session_id, record)
        for session_id, record in records.items()
        if session_id not in parents
        and record.facts is not None
        and record.facts.is_repo
        and not record.facts.is_on_target
    ]
    if not unresolved or not os.path.isdir(project):
        return parents

    ancestor_cache: dict[tuple[str, str], bool] = {}
    distance_cache: dict[tuple[str, str], int] = {}

    async def is_ancestor(earlier: str, later: str) -> bool:
        key = (earlier, later)
        if key not in ancestor_cache:
            code, _, _ = await git_run.run(
                ["git", "merge-base", "--is-ancestor", earlier, later], project
            )
            ancestor_cache[key] = code == 0
        return ancestor_cache[key]

    async def distance(earlier: str, later: str) -> int:
        key = (earlier, later)
        if key not in distance_cache:
            told = await ask(project, "rev-list", "--count", f"{earlier}..{later}")
            distance_cache[key] = int(told) if told and told.isdigit() else 10**9
        return distance_cache[key]

    refs_raw = await ask(project, "for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads")
    branch_refs: list[tuple[str, str]] = []
    for line in (refs_raw or "").splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2 and parts[0] and parts[1]:
            branch_refs.append((parts[0], parts[1]))

    for session_id, record in unresolved:
        facts = record.facts
        assert facts is not None
        effective_target = target or facts.target
        if not effective_target:
            continue
        target_ref = f"refs/heads/{effective_target}"
        for sha in (facts.base, record.start):
            if not sha or await is_ancestor(sha, target_ref):
                continue
            excluded: set[str] = {effective_target}
            if facts.branch:
                excluded.add(facts.branch)
            candidates: list[tuple[int, int, str]] = []
            for other_id, other_rec in records.items():
                if other_id == session_id:
                    continue
                other_facts = other_rec.facts
                if other_facts is None or not other_facts.is_repo or other_facts.is_on_target:
                    continue
                other_branch = other_facts.branch
                if not other_branch or other_branch == effective_target or other_branch == facts.branch:
                    continue
                other_base = other_rec.start or other_facts.base
                if other_base and await is_ancestor(sha, other_base):
                    excluded.add(other_branch)
                    continue
                if other_facts.commits <= 0 or not other_facts.tip:
                    continue
                if facts.tip and facts.tip != sha and await is_ancestor(facts.tip, other_facts.tip):
                    excluded.add(other_branch)
                    continue
                if await is_ancestor(sha, other_facts.tip):
                    dist = 0 if other_facts.tip == sha else await distance(sha, other_facts.tip)
                    candidates.append((0, dist, other_branch))
            if not candidates:
                for ref_tip, ref_name in branch_refs:
                    if ref_name in excluded:
                        continue
                    if facts.tip and facts.tip != sha and await is_ancestor(facts.tip, ref_tip):
                        continue
                    if await is_ancestor(sha, ref_tip):
                        dist = 0 if ref_tip == sha else await distance(sha, ref_tip)
                        candidates.append((1, dist, ref_name))
            if candidates:
                candidates.sort()
                parents[session_id] = candidates[0][2]
                break
    return parents


def _order_stacked[T](
    items: list[T],
    id_of: Any,
    branch_of: dict[str, str],
    parent_of: dict[str, str | None],
) -> list[T]:
    branch_to_id = {branch: sid for sid, branch in branch_of.items()}
    by_id = {id_of(item): item for item in items}
    emitted: set[str] = set()
    visiting: set[str] = set()
    ordered: list[T] = []

    def emit(sid: str) -> None:
        if sid in emitted or sid in visiting or sid not in by_id:
            return
        visiting.add(sid)
        parent_branch = parent_of.get(sid)
        parent_id = branch_to_id.get(parent_branch) if parent_branch else None
        if parent_id and parent_id != sid and parent_id in by_id:
            emit(parent_id)
        visiting.discard(sid)
        emitted.add(sid)
        ordered.append(by_id[sid])

    for item in items:
        emit(id_of(item))
    return ordered


def _checks_payload(facts: Facts, chosen: list[ChosenCheck]) -> dict[str, Any] | None:
    if not chosen:
        return None
    known = {result.check: result for result in facts.results}
    results = [known[check.id] for check in chosen if check.id in known]
    if not results:
        return None
    bad = [result for result in results if result.state != "passed"]
    passed = sum(result.passed if result.is_counted else int(result.state == "passed") for result in results)
    failed = sum(max(result.failed, 1) for result in bad)
    name = bad[0].name if bad else chosen[0].name if len(chosen) == 1 else None
    seconds = round(sum(result.seconds for result in results), 1)
    at = max((result.ended_at or "" for result in results), default="") or None
    return {
        "state": "failed" if bad else "passed",
        "name": name,
        "passed": passed,
        "failed": failed,
        "seconds": seconds,
        "at": at,
    }


def _reason(problem: Exception) -> str:
    if isinstance(problem, _NotLanded) and problem.args and isinstance(problem.args[0], str):
        return problem.args[0]
    match problem:
        case git_merge.InTheWay():
            return words.open_changes_in(problem.files)
        case git_merge.Busy() | git_work.BothSides():
            return words.IN_THE_MIDDLE
        case git_merge.SameName():
            return words.differ_in_capitals(problem.files)
        case git_work.LooksSecret():
            return words.may_hold_secrets(problem.path)
        case EngineProblem():
            return str(problem).split("\n")[0]
    return str(problem).split("\n")[0]
