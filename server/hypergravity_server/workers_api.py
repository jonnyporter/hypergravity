"""Routes for agent pacing, advice, and worker settings."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, BeforeValidator, Field, StrictBool

from . import words
from .agents import AGENT_NAMES, LOCAL_AGENT, AgentCatalog
from .agents.adapters import ADAPTERS
from .clients import is_this_mac
from .config import ConfigError, ServerConfig, normalize_worker_settings, update_saved_config
from .models import ModelInfo, is_valid_agent_id
from .pacing import USED_UP, Advice, Piece
from .rights import allow
from .work_details import clock

Guard = Callable[..., Awaitable[None]]


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Expected a number, not a boolean.")
    return value


_Int = Annotated[int, BeforeValidator(_reject_bool)]
_Float = Annotated[float, BeforeValidator(_reject_bool)]


class GuardSettingsPatch(BaseModel):
    same_error_limit: _Int | None = Field(default=None, ge=2, le=20)
    no_progress_turns: _Int | None = Field(default=None, ge=3, le=30)
    no_progress_share: _Float | None = Field(default=None, ge=0.01, le=0.50, allow_inf_nan=False)
    stall_seconds: _Int | None = Field(default=None, ge=60, le=1800)
    emptied_min_lines: _Int | None = Field(default=None, ge=20, le=5000)
    emptied_min_bytes: _Int | None = Field(default=None, ge=512, le=1048576)
    min_free_disk_gb: _Float | None = Field(default=None, ge=0.5, le=50.0, allow_inf_nan=False)
    max_run_disk_drop_gb: _Float | None = Field(default=None, ge=1.0, le=100.0, allow_inf_nan=False)


class WorkerSettingsPatch(BaseModel):
    hand_over_auto: StrictBool | None = None
    suggest_local_when_low: StrictBool | None = None
    fallback_order: list[str] | None = Field(default=None, max_length=20)
    guards: GuardSettingsPatch | None = None


async def _allowed_scope(
    path: str | None, request: Request
) -> tuple[str | None, set[str] | None]:
    is_remote = "phone" in request.scope or not is_this_mac(
        request.client.host if request.client else None
    )
    if not is_remote:
        return _project_arg(path), None
    state = request.app.state
    sessions = await state.db.list_sessions()
    known = {os.path.realpath(state.work.project_of(s)) for s in sessions}
    copies = {os.path.realpath(s.workspace_path) for s in sessions if s.is_in_copy}
    allowed = known | copies
    if path:
        resolved = Path(os.path.realpath(Path(path).expanduser()))
        if not any(resolved.is_relative_to(Path(item)) for item in allowed):
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        return str(resolved), None
    return None, allowed


async def _usable_local_models(request: Request) -> list[ModelInfo]:
    keeper = request.app.state.work
    return keeper._usable_local_models(await keeper.refresh_local_models(force=True))


def _clock_at(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    iso = datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return clock(iso)


def _advice_line(
    advice: Advice,
    names: dict[str, str],
    local_name: str | None,
) -> str | None:
    if advice.because == "plenty" and advice.plan:
        return words.advice_plenty(names.get(advice.plan, advice.plan))
    if advice.because not in ("saving", USED_UP) or not advice.plan:
        return None
    plan_name = names.get(advice.plan, advice.plan)
    until = _clock_at(advice.until)
    if advice.worker is None:
        return words.limit_starts_again(plan_name, until) if until else words.limit_used_up(plan_name)
    recommended = (
        (local_name or "This Mac")
        if advice.worker == LOCAL_AGENT
        else names.get(advice.worker, advice.worker)
    )
    if advice.because == USED_UP:
        return words.advice_used_up(recommended, plan_name, until)
    return words.advice_saving(recommended, plan_name, until)


def _ordered_plans(ready_ids: list[str], fallback_order: list[str]) -> list[str]:
    if not ready_ids:
        return []
    rank = {agent_id: idx for idx, agent_id in enumerate(fallback_order)}
    order_index = {agent_id: idx for idx, agent_id in enumerate(ready_ids)}
    if ready_ids[0] in rank:
        return sorted(ready_ids, key=lambda aid: (rank.get(aid, len(fallback_order)), order_index[aid]))
    primary, *rest = ready_ids
    return [primary, *sorted(rest, key=lambda aid: (rank.get(aid, len(fallback_order)), order_index[aid]))]


def _project_arg(path: str | None) -> str | None:
    if not path:
        return None
    return str(Path(path).expanduser())


def register_worker_routes(
    app: FastAPI, require_auth: Guard, require_this_mac: Guard
) -> None:
    guards = [Depends(require_auth)]
    only_here = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]
    settings_lock = asyncio.Lock()

    @app.get("/api/workers", dependencies=[*guards, allow("look")])
    async def get_workers(
        request: Request,
        path: str | None = Query(default=None, max_length=4096),
        days: int = Query(default=7, ge=1, le=365),
    ) -> dict[str, Any]:
        """Per-agent limits and pacing outlook, task-level advice, and worker settings."""
        project_path, allowed_projects = await _allowed_scope(path, request)
        cfg: ServerConfig = request.app.state.config
        catalog: AgentCatalog = request.app.state.agent.agents
        outcomes = request.app.state.agent.outcomes
        settings = normalize_worker_settings(cfg.workers)
        now = time.time()
        infos = catalog.infos()
        names = {**AGENT_NAMES, **{info.id: info.name for info in infos}}

        agents = []
        ready_ids = []
        for info in infos:
            if info.state == "ready":
                ready_ids.append(info.id)
            outlook = catalog.pacer.outlook(info.id, now)
            scope = project_path if allowed_projects is None else allowed_projects
            record = await outcomes.record_for(info.id, project_path=scope, days=None)
            cost = await outcomes.cost_for(info.id, project_path=scope, days=days)
            has_record = bool(record.sessions or record.landed or record.undone)
            has_cost = bool(cost.by_day or cost.tokens_in or cost.tokens_cached or cost.tokens_out)
            agents.append(
                {
                    "id": info.id,
                    "name": info.name,
                    "kind": info.kind,
                    "parent_id": info.parent_id,
                    "label": info.label,
                    "state": info.state,
                    "plan": info.plan,
                    "usage": [entry.model_dump() for entry in info.usage],
                    "outlook": asdict(outlook) if outlook is not None else None,
                    "record": record.model_dump() if has_record else None,
                    "cost": cost.model_dump() if has_cost else None,
                }
            )

        local_models = (
            await _usable_local_models(request)
            if settings["suggest_local_when_low"]
            else []
        )
        local_ids = [LOCAL_AGENT] if local_models else []
        local_name = local_models[0].display_name if local_models else None
        plans = _ordered_plans(ready_ids, settings["fallback_order"])
        advice = catalog.pacer.advise(Piece(is_hard=False), plans, local_ids, now)
        return {
            "agents": agents,
            "advice": {
                "worker": advice.worker,
                "others": list(advice.others),
                "because": advice.because,
                "plan": advice.plan,
                "until": advice.until,
                "line": _advice_line(advice, names, local_name),
            },
            "settings": settings,
        }

    @app.get("/api/workers/runs", dependencies=[*guards, allow("look")])
    async def get_worker_runs(
        request: Request,
        agent: str | None = Query(default=None, max_length=64),
        path: str | None = Query(default=None, max_length=4096),
        days: int | None = Query(default=None, ge=1, le=365),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        """Sessions behind a worker's record or cost figures, marking deleted rows."""
        project_path, allowed_projects = await _allowed_scope(path, request)
        agent_filter = agent.strip() or None if agent is not None else None
        outcomes = request.app.state.agent.outcomes
        found = await outcomes.list_runs(
            agent_id=agent_filter,
            project_path=project_path if allowed_projects is None else allowed_projects,
            days=days, limit=limit, offset=offset,
        )
        return {
            **found.model_dump(),
            "runs": [
                {
                    **row.model_dump(),
                    "project": row.project_path,
                    "minutes": row.duration_seconds / 60 if row.duration_seconds is not None else None,
                    "at": row.last_at,
                }
                for row in found.runs
            ],
            "has_more": found.offset + len(found.runs) < found.total,
        }

    @app.patch("/api/workers/settings", dependencies=only_here)
    async def update_worker_settings(
        body: WorkerSettingsPatch, request: Request
    ) -> dict[str, Any]:
        """Validate and persist worker routing and guard threshold settings."""
        cfg: ServerConfig = request.app.state.config
        catalog: AgentCatalog = request.app.state.agent.agents
        async with settings_lock:
            updated = normalize_worker_settings(cfg.workers)

            if body.hand_over_auto is not None:
                updated["hand_over_auto"] = body.hand_over_auto
            if body.suggest_local_when_low is not None:
                updated["suggest_local_when_low"] = body.suggest_local_when_low
            if body.fallback_order is not None:
                known_ids = {LOCAL_AGENT, *ADAPTERS.keys(), *(info.id for info in catalog.infos())}
                seen: set[str] = set()
                for agent_id in body.fallback_order:
                    if not is_valid_agent_id(agent_id) or agent_id not in known_ids:
                        raise HTTPException(status_code=422, detail=f"Unknown agent ID: {agent_id}.")
                    if agent_id in seen:
                        raise HTTPException(
                            status_code=422,
                            detail=f"Duplicate agent ID in fallback order: {agent_id}.",
                        )
                    seen.add(agent_id)
                updated["fallback_order"] = list(body.fallback_order)
            if body.guards is not None:
                updated["guards"].update(body.guards.model_dump(exclude_none=True))

            try:
                await asyncio.to_thread(update_saved_config, {"workers": updated})
            except (ConfigError, OSError) as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
            cfg.workers = updated
            return updated
