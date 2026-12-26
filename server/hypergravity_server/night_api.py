"""HTTP routes and shift coordination for the night shift and weekly summary page."""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Any, Literal

import aiosqlite
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel, BeforeValidator, Field, StrictBool, field_validator

from . import words
from .agents import AGENT_NAMES, LOCAL_AGENT, AgentCatalog
from .clients import is_this_mac
from .config import ServerConfig, normalize_worker_settings
from .db import utc_now
from .models import is_valid_agent_id
from .night_plan import ShiftPlan, load_agent_estimates, plan_shift
from .night_power import PowerProbe, PowerStatus
from .night_report import NightReport, build_morning_report, load_morning_report
from .night_runner import NightRunner
from .night_store import (
    DEFAULT_DISK_FLOOR_GB,
    DEFAULT_MORNING_HOUR,
    MAX_DISK_FLOOR_GB,
    MAX_MORNING_HOUR,
    MIN_DISK_FLOOR_GB,
    MIN_MORNING_HOUR,
    OWNER_KIND_NIGHT,
    TERMINAL_TASK_STATES,
    NightConflictError,
    NightNonGitError,
    NightStore,
    NightStoreError,
    NightValidationError,
    _scrub_opt,
    _shift_from_row,
)
from .rights import allow
from .week_report import build_week_report, list_week_items
from .workers_api import _ordered_plans, _usable_local_models

logger = logging.getLogger(__name__)

Guard = Callable[..., Awaitable[None]]

_RECOVERABLE_TASK_STATES = ("session_created", "dispatching", "running", "checking")
_ACTIVE_SHIFT_STATES = ("working", "stopping")


class _StartAborted(Exception):
    def __init__(self, kind: Literal["stopped", "paused"]) -> None:
        super().__init__(kind)
        self.kind = kind


def _night_lock(app: FastAPI) -> asyncio.Lock:
    lock: asyncio.Lock | None = getattr(app.state, "night_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        app.state.night_lock = lock
    return lock


async def _conditional_update_shift(
    store: NightStore,
    shift_id: str,
    *,
    allowed_states: tuple[str, ...],
    state: str,
    started_at: str | None = None,
    clear_stop_reason: bool = False,
    ended_at: str | None = None,
    stop_reason: str | None = None,
) -> dict[str, Any] | None:
    await store.ensure_schema()
    clean_reason: str | None = None
    if stop_reason is not None and not clear_stop_reason:
        folders, session_ids = await store._shift_context(shift_id)
        values, sids = await store._scrub_values(folders, session_ids=session_ids)
        clean_reason = _scrub_opt(stop_reason, values, nets=store.nets, session_ids=sids)
    marks = ", ".join("?" for _ in allowed_states)
    sets = ["state = ?", "updated_at = ?"]
    params: list[Any] = [state, utc_now()]
    if started_at is not None:
        sets.append("started_at = COALESCE(started_at, ?)")
        params.append(started_at)
    if clear_stop_reason:
        sets.append("stop_reason = NULL")
    elif clean_reason is not None:
        sets.append("stop_reason = ?")
        params.append(clean_reason)
    if ended_at is not None:
        sets.append("ended_at = ?")
        params.append(ended_at)
    params.extend([shift_id, *allowed_states])

    async def _op() -> dict[str, Any] | None:
        async with store.db._connect(isolation_level=None) as conn:
            conn.row_factory = aiosqlite.Row
            await store.db._configure_conn(conn, synchronous="FULL")
            await conn.execute("BEGIN IMMEDIATE")
            try:
                cur = await conn.execute(
                    f"UPDATE night_shifts SET {', '.join(sets)} WHERE id = ? AND state IN ({marks})",
                    params,
                )
                if not cur.rowcount:
                    await conn.execute("ROLLBACK")
                    return None
                async with conn.execute("SELECT * FROM night_shifts WHERE id = ?", (shift_id,)) as cur:
                    row = await cur.fetchone()
                await conn.execute("COMMIT")
                return _shift_from_row(row) if row is not None else None
            except Exception:
                with suppress(sqlite3.OperationalError):
                    await conn.execute("ROLLBACK")
                raise

    return await store._run_write(_op)


async def _latest_night_run(store: NightStore, shift_id: str) -> tuple[str | None, str | None]:
    await store.ensure_schema()
    async with store.db._connect() as conn:
        await store.db._configure_conn(conn, synchronous="FULL")
        async with conn.execute(
            """
            SELECT r.run_id, r.owner_id
            FROM rule_runs r
            JOIN night_tasks t ON t.id = r.owner_id
            WHERE r.owner_kind = ? AND t.shift_id = ?
            ORDER BY r.started_at DESC, r.rowid DESC
            LIMIT 1
            """,
            (OWNER_KIND_NIGHT, shift_id),
        ) as cur:
            row = await cur.fetchone()
    if row is None:
        return None, None
    return str(row[0]), str(row[1])


class ApiNightRunner(NightRunner):
    """Coordinates reserved starts, conditional pause/stop updates, and deferred tasks."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._reserved_stop = False
        self._reserved_pause = False

    def reserve(self, shift_id: str, power: PowerStatus | None) -> None:
        """Reserve runner state synchronously before spawning `start(shift_id)`."""
        self._current_shift_id = shift_id
        self._stop_requested = False
        self._pause_requested = False
        self._reserved_stop = False
        self._reserved_pause = False
        self._pause_reason = None
        self._paused_for_disk = False
        self._last_power = power

    async def _abort_start(
        self, shift_id: str, kind: Literal["stopped", "paused"]
    ) -> NightReport | None:
        if kind == "stopped":
            reason = self._pause_reason or words.NIGHT_STOPPED_BY_USER
            remaining = await self.store.list_tasks(shift_id=shift_id, states=("queued", "waiting"))
            for task in remaining:
                with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                    await self.store.update_task(
                        str(task["id"]),
                        state="waiting",
                        defer_reason=reason,
                    )
            updated = await _conditional_update_shift(
                self.store,
                shift_id,
                allowed_states=("working", "paused", "stopping"),
                state="stopped",
                ended_at=utc_now(),
                stop_reason=reason,
            )
            if updated is not None:
                return await self._finalize_report_and_notify(
                    shift_id, paused=False, stop_reason=reason
                )
            return None
        reason = self._pause_reason or words.NIGHT_NOT_STARTED
        updated = await _conditional_update_shift(
            self.store,
            shift_id,
            allowed_states=("working",),
            state="paused",
            stop_reason=reason,
        )
        if updated is not None:
            return await self._finalize_report_and_notify(
                shift_id, paused=True, stop_reason=reason
            )
        return None

    async def _check_gate(
        self,
        shift: Mapping[str, Any],
        project_paths: Sequence[str],
        *,
        for_local: bool,
    ) -> tuple[bool, PowerStatus, str | None]:
        if self._reserved_stop or self._reserved_pause:
            if self._reserved_stop:
                self._stop_requested = True
            else:
                self._pause_requested = True
            if not self._active_sessions and not self._background_monitors:
                raise _StartAborted("stopped" if self._reserved_stop else "paused")
        status_ok, status, reason = await super()._check_gate(
            shift, project_paths, for_local=for_local
        )
        if self._reserved_stop:
            self._stop_requested = True
            return False, status, self._pause_reason or words.NIGHT_STOPPED_BY_USER
        if self._reserved_pause:
            self._pause_requested = True
            return False, status, self._pause_reason or words.NIGHT_NOT_STARTED
        return status_ok, status, reason

    async def _launch_task(
        self, shift_id: str, task: Mapping[str, Any]
    ) -> asyncio.Task[None] | None:
        task_id = str(task["id"])
        fit_state = str(task.get("fit_state") or "")
        assigned = task.get("assigned_agent")
        if fit_state == "waits" or not assigned:
            reason = str(task.get("defer_reason") or words.NIGHT_WAIT_NO_AGENT)
            if str(task.get("state") or "") != "waiting":
                with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                    await self.store.update_task(task_id, state="waiting", defer_reason=reason)
            remaining = await self.store.list_tasks(
                shift_id=shift_id, states=("queued", "waiting")
            )
            has_fitting = any(
                str(item["id"]) != task_id
                and str(item.get("fit_state") or "") != "waits"
                and bool(item.get("assigned_agent"))
                for item in remaining
            )
            if not has_fitting:
                self._pause_requested = True
                self._pause_reason = reason
            return None
        return await super()._launch_task(shift_id, task)

    async def start(self, shift_id: str | None = None) -> NightReport | None:
        if shift_id is not None:
            shift = await self.store.get_shift(shift_id)
            if shift is None or str(shift["state"]) in ("stopped", "completed"):
                self._current_shift_id = None
                self._shift_task = None
                self._reserved_stop = False
                self._reserved_pause = False
                return None
            if self._reserved_stop:
                try:
                    return await self._abort_start(shift_id, "stopped")
                finally:
                    self._current_shift_id = None
                    self._shift_task = None
                    self._reserved_stop = False
                    self._reserved_pause = False
            if self._reserved_pause:
                try:
                    return await self._abort_start(shift_id, "paused")
                finally:
                    self._current_shift_id = None
                    self._shift_task = None
                    self._reserved_stop = False
                    self._reserved_pause = False
        try:
            return await super().start(shift_id)
        except _StartAborted as aborted:
            if shift_id is not None:
                return await self._abort_start(shift_id, aborted.kind)
            return None
        finally:
            self._reserved_stop = False
            self._reserved_pause = False

    async def pause(self, reason: str | None = None) -> None:
        self._reserved_pause = True
        self._pause_requested = True
        self._pause_reason = reason or words.NIGHT_NOT_STARTED
        for entry in list(self._active_sessions.values()):
            entry.event.set()
        if self._current_shift_id:
            with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                await _conditional_update_shift(
                    self.store,
                    self._current_shift_id,
                    allowed_states=("working",),
                    state="paused",
                    stop_reason=self._pause_reason,
                )

    async def stop(self, reason: str | None = None) -> None:
        self._reserved_stop = True
        self._stop_requested = True
        self._pause_reason = reason or words.NIGHT_STOPPED_BY_USER
        for entry in list(self._active_sessions.values()):
            entry.event.set()
        if self._current_shift_id:
            with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                await _conditional_update_shift(
                    self.store,
                    self._current_shift_id,
                    allowed_states=("working", "paused", "stopping"),
                    state="stopping",
                    stop_reason=self._pause_reason,
                )


def _spawn_shift_task(app: FastAPI, shift_id: str) -> asyncio.Task[None]:
    runner: NightRunner = app.state.night_runner

    async def _run_shift() -> None:
        try:
            await runner.start(shift_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Night shift %s failed unexpectedly", shift_id)

    task = asyncio.create_task(_run_shift(), name=f"hg-night-shift-{shift_id}")
    app.state.night_task = task
    runner._shift_task = task

    def _clear(done: asyncio.Task[Any]) -> None:
        if getattr(app.state, "night_task", None) is done:
            app.state.night_task = None

    task.add_done_callback(_clear)
    return task


async def _list_stale_shifts(store: NightStore) -> list[dict[str, Any]]:
    await store.ensure_schema()
    async with store.db._connect() as conn:
        conn.row_factory = aiosqlite.Row
        await store.db._configure_conn(conn, synchronous="FULL")
        async with conn.execute(
            """
            SELECT * FROM night_shifts
            WHERE state IN ('working', 'stopping')
            ORDER BY updated_at DESC, rowid DESC
            """
        ) as cur:
            return [_shift_from_row(row) for row in await cur.fetchall()]


async def _settle_recovered_shift(
    app: FastAPI,
    shift_id: str,
    *,
    state: str,
    stop_reason: str | None = None,
) -> None:
    store: NightStore = app.state.night_store
    allowed = ("working", "stopping")
    updated = await _conditional_update_shift(
        store,
        shift_id,
        allowed_states=allowed,
        state=state,
        ended_at=utc_now() if state in ("completed", "stopped") else None,
        stop_reason=stop_reason,
    )
    if updated is None:
        return
    with suppress(Exception):
        await build_morning_report(store, shift_id, nets=app.state.agent.nets, persist=True)
    events = getattr(app.state, "events", None)
    if events is not None:
        fresh = await store.get_shift(shift_id)
        if fresh is not None:
            with suppress(Exception):
                await events.night_updated(fresh)


async def recover_night_on_startup(app: FastAPI) -> None:
    """Recover open night runs and reconcile stale `working`/`stopping` shifts after startup."""
    store: NightStore = app.state.night_store
    runner: NightRunner = app.state.night_runner
    lock = _night_lock(app)
    async with lock:
        existing_task: asyncio.Task[Any] | None = getattr(app.state, "night_task", None)
        if (existing_task is not None and not existing_task.done()) or runner.is_running:
            return
        open_runs = await store.load_open_runs()
        stale_shifts = await _list_stale_shifts(store)
        if not open_runs and not stale_shifts:
            return
        await runner.recover(wait=False)
        stale_by_id: dict[str, dict[str, Any]] = {str(s["id"]): s for s in stale_shifts}
        for run in open_runs:
            task = await store.get_task(str(run["owner_id"]))
            if task is not None and task.get("shift_id"):
                sid = str(task["shift_id"])
                if sid not in stale_by_id:
                    found = await store.get_shift(sid)
                    if found is not None and str(found["state"]) in _ACTIVE_SHIFT_STATES:
                        stale_by_id[sid] = found
        if not stale_by_id:
            return

        ordered = sorted(
            stale_by_id.values(),
            key=lambda s: str(s.get("updated_at") or ""),
            reverse=True,
        )
        resumed_primary = False
        for shift in ordered:
            shift_id = str(shift["id"])
            shift_state = str(shift["state"])
            all_tasks = await store.list_tasks(shift_id=shift_id)
            queued = [t for t in all_tasks if str(t["state"]) in ("queued", "waiting")]
            active = [t for t in all_tasks if str(t["state"]) in _RECOVERABLE_TASK_STATES]
            if not queued and not active:
                target_state = "stopped" if shift_state == "stopping" else "completed"
                await _settle_recovered_shift(
                    app,
                    shift_id,
                    state=target_state,
                    stop_reason=shift.get("stop_reason") if target_state == "stopped" else None,
                )
                continue
            if shift_state == "stopping":
                await _settle_recovered_shift(
                    app,
                    shift_id,
                    state="stopped",
                    stop_reason=shift.get("stop_reason") or words.NIGHT_STOPPED_BY_USER,
                )
                continue
            if resumed_primary:
                await _settle_recovered_shift(
                    app,
                    shift_id,
                    state="paused",
                    stop_reason=words.NIGHT_NOT_STARTED,
                )
                continue

            fitting_queued = [
                t
                for t in queued
                if str(t.get("fit_state") or "") != "waits" and bool(t.get("assigned_agent"))
            ]
            has_live_monitor = bool(runner._active_sessions)
            if not active and not fitting_queued and not has_live_monitor:
                reason = (
                    str(queued[0].get("defer_reason") or words.NIGHT_WAIT_NO_AGENT)
                    if queued
                    else words.NIGHT_NOT_STARTED
                )
                await _settle_recovered_shift(
                    app,
                    shift_id,
                    state="paused",
                    stop_reason=reason,
                )
                continue

            pending = [*active, *fitting_queued]
            project_paths = list(
                dict.fromkeys(str(t["project"]) for t in pending if t.get("project"))
            )
            first_agent = (
                pending[0].get("assigned_agent")
                or pending[0].get("preferred_agent")
                or LOCAL_AGENT
                if pending
                else LOCAL_AGENT
            )
            power = await asyncio.to_thread(
                runner.probe.check,
                project_paths=project_paths,
                data_dir=store.db.db_path.parent,
                disk_floor_gb=float(shift["disk_floor_gb"]),
                only_when_idle=bool(shift["only_when_idle"]),
                for_local=str(first_agent) == LOCAL_AGENT,
            )
            disk_paused = await store.get_disk_paused()
            if not has_live_monitor and (disk_paused or not power.can_start):
                reason = (
                    (power.reason if power.disk_low_path else words.NIGHT_DISK_FULL_PAUSE)
                    if disk_paused
                    else (power.reason or words.NIGHT_DISK_FULL_PAUSE)
                )
                await _settle_recovered_shift(app, shift_id, state="paused", stop_reason=reason)
                continue
            if isinstance(runner, ApiNightRunner):
                runner.reserve(shift_id, power)
            else:
                runner._current_shift_id = shift_id
                runner._stop_requested = False
                runner._pause_requested = False
                runner._pause_reason = None
                runner._paused_for_disk = False
                runner._last_power = power
            _spawn_shift_task(app, shift_id)
            resumed_primary = True
            events = getattr(app.state, "events", None)
            if events is not None:
                fresh = await store.get_shift(shift_id)
                if fresh is not None:
                    with suppress(Exception):
                        await events.night_updated(fresh)


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Expected a number, not a boolean.")
    return value


_Int = Annotated[int, BeforeValidator(_reject_bool)]
_Float = Annotated[float, BeforeValidator(_reject_bool)]


class AddNightTaskRequest(BaseModel):
    project: str = Field(min_length=1, max_length=4096)
    prompt: str = Field(min_length=1, max_length=50_000)
    source: Literal["composer", "issue", "open_point"] = "composer"
    source_ref: str | None = Field(default=None, max_length=500)
    title: str | None = Field(default=None, max_length=200)
    preferred_agent: str | None = Field(default=None, max_length=64)
    agent_mode: Literal["ask", "plan", "agent", "auto"] = "agent"
    sandbox_policy: Literal["workspace", "read_only"] = "workspace"
    auto_approve: bool = True

    @field_validator("preferred_agent")
    @classmethod
    def _clean_preferred_agent(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not is_valid_agent_id(cleaned):
            raise ValueError("Invalid preferred_agent.")
        return cleaned


class ReorderNightPlanRequest(BaseModel):
    ids: list[str] = Field(max_length=1000)


class NightSettingsPatch(BaseModel):
    morning_hour: _Int | None = Field(default=None, ge=MIN_MORNING_HOUR, le=MAX_MORNING_HOUR)
    disk_floor_gb: _Float | None = Field(
        default=None,
        ge=MIN_DISK_FLOOR_GB,
        le=MAX_DISK_FLOOR_GB,
        allow_inf_nan=False,
    )
    only_when_idle: StrictBool | None = None


class StartNightRequest(BaseModel):
    plan_hash: str = Field(min_length=1, max_length=64)


class MarkReportSeenRequest(BaseModel):
    shift_id: str | None = Field(default=None, max_length=100)


def public_shift(shift: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return shift metadata without shipping raw `report_json` on polls or events."""
    if shift is None:
        return None
    out = {key: value for key, value in shift.items() if key != "report_json"}
    if "report_json" in shift:
        out["has_report"] = bool(shift.get("report_json"))
    return out


def _public_task(task: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in task.items() if key != "prompt"}


def _report_summary(report: NightReport | None) -> dict[str, Any] | None:
    if report is None:
        return None
    return {
        "shift_id": report.shift_id,
        "is_unread": report.is_unread,
        "ended_at": report.ended_at,
        "stop_reason": report.stop_reason,
        "ready_count": len(report.ready),
        "needs_you_count": len(report.needs_you),
        "not_done_count": len(report.not_done),
        "estimated_usd": report.cost.estimated_usd,
        "duration_seconds": report.cost.duration_seconds,
    }


def _is_remote(request: Request) -> bool:
    return "phone" in request.scope or not is_this_mac(
        request.client.host if request.client else None
    )


async def _known_projects(request: Request) -> set[str]:
    state = request.app.state
    return {
        os.path.realpath(state.work.project_of(session))
        for session in await state.db.list_sessions()
    }


async def _check_remote_project(request: Request, raw_path: str) -> str:
    if not _is_remote(request):
        return raw_path
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
    known = await _known_projects(request)
    if os.path.realpath(str(candidate)) not in known:
        raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
    return raw_path


async def _week_scope(
    request: Request, path: str | None, project: str | None
) -> tuple[str | None, set[str] | None]:
    clean_path = path.strip() if isinstance(path, str) and path.strip() else None
    clean_project = project.strip() if isinstance(project, str) and project.strip() else None
    allowed_projects: set[str] | None = None
    if _is_remote(request):
        allowed_projects = await _known_projects(request)
        for raw in (clean_path, clean_project):
            if raw is None:
                continue
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute() or os.path.realpath(str(candidate)) not in allowed_projects:
                raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
    if clean_path is not None and clean_project is not None:
        if os.path.realpath(Path(clean_path).expanduser()) != os.path.realpath(
            Path(clean_project).expanduser()
        ):
            raise HTTPException(status_code=422, detail="Give path or project, not two different folders.")
    effective = clean_path if clean_path is not None else clean_project
    return effective, allowed_projects


def _agent_names(request: Request) -> dict[str, str]:
    catalog: AgentCatalog = request.app.state.agent.agents
    return {**AGENT_NAMES, **{info.id: info.name for info in catalog.infos()}}


async def _current_settings(
    store: NightStore, current_shift: Mapping[str, Any] | None
) -> dict[str, Any]:
    source = current_shift
    if source is None:
        source = await store.get_last_report_shift()
    if source is None:
        return {
            "morning_hour": DEFAULT_MORNING_HOUR,
            "disk_floor_gb": DEFAULT_DISK_FLOOR_GB,
            "only_when_idle": False,
        }
    return {
        "morning_hour": int(source["morning_hour"]),
        "disk_floor_gb": float(source["disk_floor_gb"]),
        "only_when_idle": bool(source["only_when_idle"]),
    }


async def _build_plan(
    request: Request,
    tasks: Sequence[Mapping[str, Any]],
    morning_hour: int,
) -> ShiftPlan:
    cfg: ServerConfig = request.app.state.config
    catalog: AgentCatalog = request.app.state.agent.agents
    worker_settings = normalize_worker_settings(cfg.workers)
    infos = catalog.infos()
    ready_ids = [info.id for info in infos if info.state == "ready"]
    ordered_ready = _ordered_plans(ready_ids, worker_settings["fallback_order"])
    plan_ids = [aid for aid in ordered_ready if aid != LOCAL_AGENT]
    local_models = await _usable_local_models(request)
    local_ids = [LOCAL_AGENT] if local_models else []
    local_names = {LOCAL_AGENT: local_models[0].display_name} if local_models else {}
    agent_names = {**AGENT_NAMES, **{info.id: info.name for info in infos}}
    outcomes = getattr(request.app.state.agent, "outcomes", None)
    estimates = await load_agent_estimates(outcomes, [*plan_ids, *local_ids])
    return plan_shift(
        tasks,
        catalog.pacer,
        plans=plan_ids,
        local=local_ids,
        morning_hour=morning_hour,
        estimates=estimates,
        agent_names=agent_names,
        local_names=local_names,
    )


async def _emit_night(request: Request, shift_id: str | None) -> dict[str, Any] | None:
    store: NightStore = request.app.state.night_store
    shift = await store.get_shift(shift_id) if shift_id else await store.get_current_shift()
    if shift is not None:
        events = getattr(request.app.state, "events", None)
        if events is not None:
            with suppress(Exception):
                await events.night_updated(shift)
    return shift


def _handle_store_error(exc: NightStoreError) -> HTTPException:
    if isinstance(exc, NightNonGitError):
        return HTTPException(status_code=409, detail=exc.detail)
    if isinstance(exc, NightValidationError):
        return HTTPException(status_code=422, detail=exc.detail)
    if isinstance(exc, NightConflictError):
        return HTTPException(status_code=409, detail=exc.detail)
    return HTTPException(status_code=500, detail=str(exc))


def register_night_routes(
    app: FastAPI, require_auth: Guard, require_this_mac: Guard
) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    answer_guards = [Depends(require_auth), allow("answer")]
    all_guards = [Depends(require_auth), allow("all")]
    mac_guards = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    @app.get("/api/night", dependencies=look_guards)
    async def get_night(request: Request) -> dict[str, Any]:
        """Return active or draft shift state, live power gates, settings, and latest report summary."""
        store: NightStore = request.app.state.night_store
        runner: NightRunner = request.app.state.night_runner
        probe: PowerProbe = runner.probe
        shift = await store.get_current_shift()
        settings = await _current_settings(store, shift)
        tasks = await store.list_tasks(shift_id=str(shift["id"])) if shift is not None else []
        queued = [t for t in tasks if t["state"] in ("queued", "waiting")]
        project_paths = list(dict.fromkeys(str(t["project"]) for t in queued if t.get("project")))
        power = await asyncio.to_thread(
            probe.check,
            project_paths=project_paths,
            data_dir=store.db.db_path.parent,
            disk_floor_gb=settings["disk_floor_gb"],
            only_when_idle=settings["only_when_idle"],
        )
        disk_paused = await store.get_disk_paused()
        last_report_shift = await store.get_last_report_shift()
        last_report: NightReport | None = None
        if last_report_shift is not None:
            last_report = await load_morning_report(
                store,
                str(last_report_shift["id"]),
                nets=request.app.state.agent.nets,
            )
        return {
            "shift": public_shift(shift),
            "power": power.model_dump(),
            "settings": settings,
            "disk_paused": disk_paused,
            "queued_count": len(queued),
            "tasks": [_public_task(task) for task in tasks],
            "last_report": _report_summary(last_report),
            "night_keep_awake": bool(runner.keep_awake),
        }

    @app.get("/api/night/plan", dependencies=look_guards)
    async def get_night_plan(request: Request) -> dict[str, Any]:
        """Build the pre-flight night shift plan without mutating the pacer."""
        store: NightStore = request.app.state.night_store
        shift = await store.get_current_shift()
        settings = await _current_settings(store, shift)
        queued = (
            await store.list_tasks(shift_id=str(shift["id"]), states=("queued", "waiting"))
            if shift is not None
            else []
        )
        plan = await _build_plan(request, queued, settings["morning_hour"])
        return plan.model_dump()

    @app.post("/api/night/tasks", dependencies=all_guards)
    async def add_night_task(body: AddNightTaskRequest, request: Request) -> dict[str, Any]:
        """Queue a Git-backed task for the next draft night shift."""
        await _check_remote_project(request, body.project)
        store: NightStore = request.app.state.night_store
        async with _night_lock(request.app):
            try:
                task = await store.add_task(
                    project=body.project,
                    prompt=body.prompt,
                    source=body.source,
                    source_ref=body.source_ref,
                    title=body.title,
                    preferred_agent=body.preferred_agent,
                    agent_mode=body.agent_mode,
                    sandbox_policy=body.sandbox_policy,
                    auto_approve=body.auto_approve,
                )
            except NightStoreError as exc:
                raise _handle_store_error(exc) from exc
        await _emit_night(request, str(task["shift_id"]) if task.get("shift_id") else None)
        return task

    @app.delete("/api/night/tasks/{task_id}", dependencies=all_guards)
    async def delete_night_task(
        task_id: Annotated[str, PathParam(min_length=1, max_length=100)],
        request: Request,
    ) -> dict[str, Any]:
        """Remove a queued or waiting task from the night queue."""
        store: NightStore = request.app.state.night_store
        async with _night_lock(request.app):
            existing = await store.get_task(task_id)
            if existing is None:
                raise HTTPException(status_code=404, detail=words.NIGHT_TASK_NOT_FOUND)
            if existing.get("shift_id"):
                task_shift = await store.get_shift(str(existing["shift_id"]))
                if task_shift is not None and str(task_shift["state"]) in _ACTIVE_SHIFT_STATES:
                    raise HTTPException(status_code=409, detail=words.NIGHT_ALREADY_RUNNING)
            try:
                removed = await store.remove_task(task_id)
            except NightStoreError as exc:
                raise _handle_store_error(exc) from exc
            if not removed:
                raise HTTPException(status_code=404, detail=words.NIGHT_TASK_NOT_FOUND)
        await _emit_night(request, str(existing["shift_id"]) if existing.get("shift_id") else None)
        return {"deleted": True, "id": task_id}

    @app.post("/api/night/plan/reorder", dependencies=all_guards)
    async def reorder_night_plan(
        body: ReorderNightPlanRequest, request: Request
    ) -> dict[str, Any]:
        """Reorder queued tasks and return the refreshed plan and `plan_hash`."""
        store: NightStore = request.app.state.night_store
        async with _night_lock(request.app):
            current = await store.get_current_shift()
            if current is not None and str(current["state"]) in _ACTIVE_SHIFT_STATES:
                raise HTTPException(status_code=409, detail=words.NIGHT_ALREADY_RUNNING)
            try:
                await store.reorder_tasks(body.ids)
            except NightStoreError as exc:
                raise _handle_store_error(exc) from exc
            shift = await store.get_current_shift()
            settings = await _current_settings(store, shift)
            queued = (
                await store.list_tasks(shift_id=str(shift["id"]), states=("queued", "waiting"))
                if shift is not None
                else []
            )
            plan = await _build_plan(request, queued, settings["morning_hour"])
        await _emit_night(request, str(shift["id"]) if shift is not None else None)
        return plan.model_dump()

    @app.patch("/api/night/settings", dependencies=mac_guards)
    async def patch_night_settings(
        body: NightSettingsPatch, request: Request
    ) -> dict[str, Any]:
        """Update morning target hour, disk floor, or idle-only gate on this Mac."""
        store: NightStore = request.app.state.night_store
        async with _night_lock(request.app):
            current = await store.get_current_shift()
            if current is not None and str(current["state"]) in _ACTIVE_SHIFT_STATES:
                raise HTTPException(status_code=409, detail=words.NIGHT_ALREADY_RUNNING)
            try:
                shift = await store.update_settings(
                    morning_hour=body.morning_hour,
                    disk_floor_gb=body.disk_floor_gb,
                    only_when_idle=body.only_when_idle,
                )
            except NightStoreError as exc:
                raise _handle_store_error(exc) from exc
        await _emit_night(request, str(shift["id"]))
        return {
            "shift_id": str(shift["id"]),
            "morning_hour": int(shift["morning_hour"]),
            "disk_floor_gb": float(shift["disk_floor_gb"]),
            "only_when_idle": bool(shift["only_when_idle"]),
        }

    @app.post("/api/night/start", dependencies=all_guards)
    async def start_night(body: StartNightRequest, request: Request) -> Any:
        """Start the current shift after verifying `plan_hash`, fitting tasks, and live power gates."""
        store: NightStore = request.app.state.night_store
        runner: NightRunner = request.app.state.night_runner
        probe: PowerProbe = runner.probe
        async with _night_lock(request.app):
            existing_task: asyncio.Task[Any] | None = getattr(request.app.state, "night_task", None)
            if (existing_task is not None and not existing_task.done()) or runner.is_running:
                raise HTTPException(status_code=409, detail=words.NIGHT_ALREADY_RUNNING)
            shift = await store.get_current_shift()
            if shift is None:
                raise HTTPException(status_code=409, detail=words.NIGHT_NO_TASKS)
            shift_id = str(shift["id"])
            state = str(shift["state"])
            if state in _ACTIVE_SHIFT_STATES:
                raise HTTPException(status_code=409, detail=words.NIGHT_ALREADY_RUNNING)
            all_tasks = await store.list_tasks(shift_id=shift_id)
            queued = [t for t in all_tasks if t["state"] in ("queued", "waiting")]
            recoverable = [t for t in all_tasks if t["state"] in _RECOVERABLE_TASK_STATES]
            if not recoverable and not queued:
                raise HTTPException(status_code=409, detail=words.NIGHT_NO_TASKS)
            plan = await _build_plan(request, queued, int(shift["morning_hour"]))
            if body.plan_hash != plan.plan_hash:
                return JSONResponse(
                    status_code=409,
                    content={
                        "detail": words.NIGHT_PLAN_CHANGED,
                        "plan_hash": plan.plan_hash,
                    },
                )
            fitting_items = [
                item for item in plan.items if item.fit == "fits" and item.assigned_agent
            ]
            if not recoverable and not fitting_items:
                detail = plan.items[0].reason if plan.items else words.NIGHT_WAIT_NO_AGENT
                raise HTTPException(status_code=409, detail=detail)
            fitting_ids = {item.id for item in fitting_items}
            runnable_queued = [t for t in queued if str(t["id"]) in fitting_ids]
            pending = [*recoverable, *runnable_queued]
            project_paths = list(
                dict.fromkeys(str(t["project"]) for t in pending if t.get("project"))
            )
            first_agent = (
                recoverable[0].get("assigned_agent")
                or recoverable[0].get("preferred_agent")
                or LOCAL_AGENT
                if recoverable
                else fitting_items[0].assigned_agent
            )
            first_local = str(first_agent) == LOCAL_AGENT
            power = await asyncio.to_thread(
                probe.check,
                project_paths=project_paths,
                data_dir=store.db.db_path.parent,
                disk_floor_gb=float(shift["disk_floor_gb"]),
                only_when_idle=bool(shift["only_when_idle"]),
                for_local=first_local,
            )
            disk_paused = await store.get_disk_paused()
            if disk_paused and (not power.can_start or power.disk_low_path is not None):
                detail = power.reason if power.disk_low_path else words.NIGHT_DISK_FULL_PAUSE
                raise HTTPException(status_code=409, detail=detail)
            if not power.can_start:
                raise HTTPException(
                    status_code=409, detail=power.reason or words.NIGHT_DISK_FULL_PAUSE
                )
            if first_local and not power.can_start_local:
                raise HTTPException(
                    status_code=409, detail=power.reason or words.NIGHT_LOW_MEMORY
                )
            if disk_paused:
                run_id, task_id = await _latest_night_run(store, shift_id)
                await store.set_disk_paused(
                    False,
                    run_id=run_id,
                    task_id=task_id,
                    reason="Disk space recovered.",
                )
            if plan.items:
                await store.apply_plan(plan, shift_id=shift_id)
            reserved_shift = await _conditional_update_shift(
                store,
                shift_id,
                allowed_states=("draft", "paused"),
                state="working",
                started_at=shift.get("started_at") or utc_now(),
                clear_stop_reason=True,
            )
            if reserved_shift is None:
                raise HTTPException(status_code=409, detail=words.NIGHT_ALREADY_RUNNING)
            if isinstance(runner, ApiNightRunner):
                runner.reserve(shift_id, power)
            else:
                runner._current_shift_id = shift_id
                runner._stop_requested = False
                runner._pause_requested = False
                runner._pause_reason = None
                runner._paused_for_disk = False
                runner._last_power = power
            _spawn_shift_task(request.app, shift_id)
        await _emit_night(request, shift_id)
        return {"status": "starting", "shift_id": shift_id, "plan_hash": plan.plan_hash}

    @app.post("/api/night/pause", dependencies=answer_guards)
    async def pause_night(request: Request) -> dict[str, Any]:
        """Pause the active night shift without starting new tasks."""
        store: NightStore = request.app.state.night_store
        runner: NightRunner = request.app.state.night_runner
        async with _night_lock(request.app):
            active_task: asyncio.Task[Any] | None = getattr(request.app.state, "night_task", None)
            task_alive = active_task is not None and not active_task.done()
            shift = await store.get_current_shift()
            if not runner.is_running and not task_alive and (
                shift is None or str(shift["state"]) not in ("working", "paused", "stopping")
            ):
                raise HTTPException(status_code=409, detail=words.NIGHT_NO_ACTIVE_SHIFT)
            await runner.pause()
            if shift is not None and not runner.is_running and not task_alive:
                await _conditional_update_shift(
                    store,
                    str(shift["id"]),
                    allowed_states=("working",),
                    state="paused",
                    stop_reason=words.NIGHT_NOT_STARTED,
                )
        fresh = await _emit_night(request, str(shift["id"]) if shift is not None else None)
        if fresh is not None and str(fresh["state"]) in ("completed", "stopped"):
            return {"status": str(fresh["state"]), "shift": public_shift(fresh)}
        return {"status": "paused", "shift": public_shift(fresh)}

    @app.post("/api/night/stop", dependencies=answer_guards)
    async def stop_night(request: Request) -> dict[str, Any]:
        """Stop the active night shift cleanly, keeping saved changes in each copy."""
        store: NightStore = request.app.state.night_store
        runner: NightRunner = request.app.state.night_runner
        async with _night_lock(request.app):
            active_task: asyncio.Task[Any] | None = getattr(request.app.state, "night_task", None)
            task_alive = active_task is not None and not active_task.done()
            shift = await store.get_current_shift()
            if not runner.is_running and not task_alive and (
                shift is None or str(shift["state"]) not in ("working", "paused", "stopping")
            ):
                raise HTTPException(status_code=409, detail=words.NIGHT_NO_ACTIVE_SHIFT)
            await runner.stop()
            if shift is not None and not runner.is_running and not task_alive:
                await _conditional_update_shift(
                    store,
                    str(shift["id"]),
                    allowed_states=("working", "paused", "stopping"),
                    state="stopped",
                    ended_at=utc_now(),
                    stop_reason=words.NIGHT_STOPPED_BY_USER,
                )
        fresh = await _emit_night(request, str(shift["id"]) if shift is not None else None)
        if fresh is not None and str(fresh["state"]) == "completed":
            return {"status": "completed", "shift": public_shift(fresh)}
        return {
            "status": "stopping" if (runner.is_running or task_alive) else "stopped",
            "shift": public_shift(fresh),
        }

    @app.get("/api/night/report", dependencies=look_guards)
    async def get_night_report(
        request: Request,
        shift_id: str | None = Query(default=None, max_length=100),
    ) -> dict[str, Any]:
        """Return the full deterministic morning report."""
        store: NightStore = request.app.state.night_store
        report = await load_morning_report(
            store,
            shift_id,
            nets=request.app.state.agent.nets,
        )
        if report is None:
            raise HTTPException(status_code=404, detail=words.NIGHT_NO_REPORT)
        return report.model_dump()

    @app.post("/api/night/report/seen", dependencies=look_guards)
    async def mark_night_report_seen(
        request: Request,
        body: MarkReportSeenRequest | None = None,
        shift_id: str | None = Query(default=None, max_length=100),
    ) -> dict[str, Any]:
        """Mark the latest (or named) morning report as read across devices."""
        store: NightStore = request.app.state.night_store
        target_id = body.shift_id if (body is not None and body.shift_id) else shift_id
        updated = await store.mark_report_seen(target_id)
        if updated is None:
            return {"seen": False, "shift_id": None}
        await _emit_night(request, str(updated["id"]))
        return {"seen": True, "shift_id": str(updated["id"])}

    @app.get("/api/week", dependencies=look_guards)
    async def get_week(
        request: Request,
        days: int = Query(default=7, ge=1, le=365),
        path: str | None = Query(default=None, max_length=4096),
        project: str | None = Query(default=None, max_length=4096),
    ) -> dict[str, Any]:
        """Return the five-section weekly summary scoped to known projects for paired phones."""
        effective_path, allowed_projects = await _week_scope(request, path, project)
        report = await build_week_report(
            request.app.state.db,
            days=days,
            path=effective_path,
            allowed_projects=allowed_projects,
            agent_names=_agent_names(request),
        )
        return report.model_dump()

    @app.get("/api/week/items", dependencies=look_guards)
    async def get_week_items(
        request: Request,
        metric: str = Query(..., min_length=1, max_length=200),
        days: int = Query(default=7, ge=1, le=365),
        path: str | None = Query(default=None, max_length=4096),
        project: str | None = Query(default=None, max_length=4096),
        limit: int = Query(default=200, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        """List contributing sessions behind a weekly summary metric."""
        effective_path, allowed_projects = await _week_scope(request, path, project)
        try:
            items = await list_week_items(
                request.app.state.db,
                metric,
                days=days,
                path=effective_path,
                allowed_projects=allowed_projects,
                agent_names=_agent_names(request),
                limit=limit,
                offset=offset,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return items.model_dump()
