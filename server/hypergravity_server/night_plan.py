"""Pre-flight night-shift planner wrapping `Pacer.advise` with sequential budget tracking."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from . import i18n, words
from .agents.checks import AGENT_NAMES
from .models import AgentMode
from .pacing import Pacer, Piece

DEFAULT_MORNING_HOUR = 7
MIN_MORNING_HOUR = 4
MAX_MORNING_HOUR = 11

# Fallback estimates until l5-3 (`outcomes.py`) supplies historical medians.
DEFAULT_FIVE_HOUR_SHARE = 0.05
DEFAULT_WEEKLY_SHARE = 0.01
DEFAULT_TASK_MINUTES = 10.0

_FIVE_HOURS = 5 * 3600
_SIX_HOURS = 6 * 3600
_WEEK = 7 * 24 * 3600
_EPS = 1e-9
_LOCAL_IDS = frozenset({"local"})
_ALLOWED_SANDBOX_POLICIES = frozenset({"workspace", "read_only"})


@dataclass(frozen=True, slots=True)
class TaskEstimate:
    """Estimated per-task budget share and wall-clock duration."""

    five_hour_share: float = DEFAULT_FIVE_HOUR_SHARE
    weekly_share: float = DEFAULT_WEEKLY_SHARE
    minutes: float = DEFAULT_TASK_MINUTES


@dataclass
class _WindowBudget:
    name: str
    used: float
    remaining: float
    resets_at: float | None
    is_short: bool
    span: int = _WEEK


class PlanItem(BaseModel):
    """One queued task's pre-flight assignment and fit result."""

    id: str
    position: int
    project: str
    title: str
    assigned_agent: str | None = None
    agent_name: str
    agent_mode: AgentMode = "agent"
    sandbox_policy: Literal["workspace", "read_only"] = "workspace"
    auto_approve: bool = True
    fit: Literal["fits", "waits"]
    reason: str

    @field_validator("reason", mode="wrap")
    @classmethod
    def _keep_label(cls, value: object, handler: Any) -> str:
        clean = handler(value)
        return value if isinstance(value, str) and value == clean else clean

    estimated_minutes: float
    estimated_limit_share: float | None = None
    remaining_share: float | None = None
    advice_because: str | None = None


class ShiftPlan(BaseModel):
    """Complete pre-flight plan preview returned by `GET /api/night/plan`."""

    plan_hash: str
    morning_target: str
    fits_count: int
    waits_count: int
    not_touched: list[str] = Field(default_factory=lambda: list(words.NIGHT_NOT_TOUCHED))
    items: list[PlanItem] = Field(default_factory=list)
    available_minutes: float
    estimated_minutes: float


def compute_morning_target(
    morning_hour: int = DEFAULT_MORNING_HOUR,
    *,
    now: datetime | None = None,
    tz: tzinfo | None = None,
) -> tuple[datetime, datetime]:
    """Return `(local_now, morning_target)` with the offset valid at each timestamp."""
    if isinstance(morning_hour, bool) or not isinstance(morning_hour, int):
        raise ValueError("Morning hour must be an integer between 4 and 11.")
    if not (MIN_MORNING_HOUR <= morning_hour <= MAX_MORNING_HOUR):
        raise ValueError("Morning hour must be between 4 and 11.")

    if tz is None:
        if now is None:
            local_now = datetime.now().astimezone()
        elif now.tzinfo is None:
            local_now = now.astimezone()
        else:
            local_now = now.astimezone()

        def _at_hour(day: Any) -> datetime:
            return datetime(day.year, day.month, day.day, morning_hour, 0, 0).astimezone()
    else:
        if now is None:
            local_now = datetime.now(tz)
        elif now.tzinfo is None:
            local_now = now.replace(tzinfo=tz)
        else:
            local_now = now.astimezone(tz)

        def _at_hour(day: Any) -> datetime:
            return datetime(day.year, day.month, day.day, morning_hour, 0, 0, tzinfo=tz)

    target = _at_hour(local_now.date())
    if target.timestamp() <= local_now.timestamp():
        target = _at_hour(local_now.date() + timedelta(days=1))
    return local_now, target


def _valid_positive(value: object, *, maximum: float | None = None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        return None
    if maximum is not None and number > maximum:
        return None
    return number


def _clean_estimate(raw: TaskEstimate | Mapping[str, Any] | None) -> TaskEstimate:
    if raw is None:
        return TaskEstimate()
    if isinstance(raw, Mapping):
        five = _valid_positive(raw.get("five_hour_share"), maximum=1.0)
        week = _valid_positive(raw.get("weekly_share"), maximum=1.0)
        mins = _valid_positive(raw.get("minutes"))
    else:
        five = _valid_positive(getattr(raw, "five_hour_share", None), maximum=1.0)
        week = _valid_positive(getattr(raw, "weekly_share", None), maximum=1.0)
        mins = _valid_positive(getattr(raw, "minutes", None))
    return TaskEstimate(
        five_hour_share=five if five is not None else DEFAULT_FIVE_HOUR_SHARE,
        weekly_share=week if week is not None else DEFAULT_WEEKLY_SHARE,
        minutes=mins if mins is not None else DEFAULT_TASK_MINUTES,
    )


def resolve_estimate(
    agent_id: str | None,
    project: str | None = None,
    estimates: Mapping[str | tuple[str, str], TaskEstimate | Mapping[str, Any]] | None = None,
) -> TaskEstimate:
    """Look up a task estimate for `(agent_id, project)` or `agent_id`, falling back to defaults."""
    if not estimates or not agent_id:
        return TaskEstimate()
    if project is not None and (agent_id, project) in estimates:
        return _clean_estimate(estimates[(agent_id, project)])
    if agent_id in estimates:
        return _clean_estimate(estimates[agent_id])
    return TaskEstimate()


async def load_agent_estimates(
    outcomes: Any | None,
    agent_ids: Sequence[str],
    *,
    project_path: str | None = None,
    days: int = 30,
) -> dict[str, TaskEstimate]:
    """Read optional medians from `outcomes.py` (l5-3) with safe fallbacks when unavailable."""
    unique_ids = list(dict.fromkeys(agent_ids))
    if outcomes is None:
        return {aid: TaskEstimate() for aid in unique_ids}
    record_for = getattr(outcomes, "record_for", None)
    if not callable(record_for):
        return {aid: TaskEstimate() for aid in unique_ids}

    result: dict[str, TaskEstimate] = {}
    for aid in unique_ids:
        try:
            record = await record_for(aid, project_path=project_path, days=days)
        except Exception:
            result[aid] = TaskEstimate()
            continue
        if record is None:
            result[aid] = TaskEstimate()
            continue
        five = _valid_positive(getattr(record, "median_five_hour_share", None), maximum=1.0)
        week = _valid_positive(getattr(record, "median_weekly_share", None), maximum=1.0)
        mins = _valid_positive(getattr(record, "median_minutes", None))
        result[aid] = TaskEstimate(
            five_hour_share=five if five is not None else DEFAULT_FIVE_HOUR_SHARE,
            weekly_share=week if week is not None else DEFAULT_WEEKLY_SHARE,
            minutes=mins if mins is not None else DEFAULT_TASK_MINUTES,
        )
    return result


def _is_long_span(name: str, span: int) -> bool:
    return name == "Week" or span != _FIVE_HOURS


def _is_short_window(name: str, resets_at: float | None, now_ts: float) -> bool:
    if name == "5 hours":
        return True
    if name == "Week":
        return False
    return resets_at is not None and 0 < resets_at - now_ts <= _SIX_HOURS


def _share_cost(window: _WindowBudget, estimate: TaskEstimate) -> float:
    return estimate.five_hour_share if window.is_short else estimate.weekly_share


def _clock_label(dt: datetime) -> str:
    return i18n.clock(dt)


def _format_reset(until_ts: float | None, local_now: datetime, tz: tzinfo | None) -> str | None:
    if until_ts is None:
        return None
    if tz is None:
        at = datetime.fromtimestamp(until_ts).astimezone()
    else:
        at = datetime.fromtimestamp(until_ts, tz=tz)
    days = (at.date() - local_now.date()).days
    time_part = _clock_label(at)
    if days <= 0:
        day = None
    elif days == 1:
        day = words.TOMORROW
    elif days < 7:
        day = i18n.date(at, True)
    else:
        day = i18n.date(at, False)
    return words.at_a_time(time_part, day)


def _agent_label(
    agent_id: str | None,
    *,
    local_set: frozenset[str],
    agent_names: Mapping[str, str],
    local_names: Mapping[str, str],
) -> str:
    if agent_id is None:
        return ""
    if agent_id in local_set or agent_id in _LOCAL_IDS:
        return local_names.get(agent_id) or agent_names.get(agent_id) or "This Mac"
    return agent_names.get(agent_id) or AGENT_NAMES.get(agent_id) or agent_id


def _clone_budgets(
    pacer: Pacer,
    plans: Sequence[str],
    now_ts: float,
    morning_ts: float,
) -> tuple[Pacer, dict[str, list[_WindowBudget]], dict[str, float]]:
    working = Pacer(file=None)
    windows_by_plan: dict[str, list[_WindowBudget]] = {}
    blocked_until: dict[str, float] = {}
    raw_plans = getattr(pacer, "_plans", None)

    for plan in plans:
        tracked: list[_WindowBudget] = []
        if isinstance(raw_plans, Mapping):
            src = raw_plans.get(plan)
            if not isinstance(src, Mapping):
                windows_by_plan[plan] = tracked
                continue
            src_limits = src.get("limits")
            limits_map = src_limits if isinstance(src_limits, Mapping) else {}
            had_long = False
            has_surviving_long = False
            kept_limits: dict[str, dict[str, Any]] = {}
            full_ends: list[float] = []
            for raw_name, limit in limits_map.items():
                name = str(raw_name)
                raw_span = int(limit.get("span") or _WEEK)
                if _is_long_span(name, raw_span):
                    had_long = True
                raw_ends = limit.get("ends")
                ends = float(raw_ends) if raw_ends is not None else None
                # Only windows still active past morning_target constrain overnight budget.
                if ends is not None and ends < morning_ts:
                    continue
                is_long = _is_long_span(name, raw_span)
                if is_long:
                    has_surviving_long = True
                used = max(0.0, min(1.0, float(limit.get("used") or 0.0)))
                kept_limits[name] = {"used": used, "ends": ends, "span": raw_span}
                tracked.append(
                    _WindowBudget(
                        name=name,
                        used=used,
                        remaining=max(0.0, 1.0 - used),
                        resets_at=ends,
                        is_short=not is_long,
                        span=raw_span,
                    )
                )
                if used >= 1.0 and ends is not None and ends >= morning_ts:
                    full_ends.append(ends)
            raw_no = src.get("no")
            kept_no = float(raw_no) if raw_no is not None and float(raw_no) >= morning_ts else None
            if kept_no is not None:
                full_ends.append(kept_no)
            saves = bool(src.get("saves", False))
            if had_long and not has_surviving_long:
                saves = False
            # Preserve exact `span` and `saves` hysteresis without mutating caller's Pacer.
            working._plans[plan] = {
                "at": float(src.get("at") or 0.0),
                "limits": kept_limits,
                "no": kept_no,
                "saves": saves,
            }
            windows_by_plan[plan] = tracked
            if full_ends:
                blocked_until[plan] = max(full_ends)
            continue

        outlook = pacer.outlook(plan, now_ts)
        raw_readings = pacer.readings(plan, now_ts)
        cloned_readings: list[dict[str, Any]] = []
        for entry in raw_readings:
            name = str(entry.get("name") or "")
            resets_at = entry.get("resets_at")
            ends = float(resets_at) if resets_at is not None else None
            if ends is not None and ends < morning_ts:
                continue
            used = max(0.0, min(1.0, float(entry.get("used") or 0.0)))
            is_short = _is_short_window(name, ends, now_ts)
            tracked.append(
                _WindowBudget(
                    name=name,
                    used=used,
                    remaining=max(0.0, 1.0 - used),
                    resets_at=ends,
                    is_short=is_short,
                    span=_FIVE_HOURS if is_short else _WEEK,
                )
            )
            cloned_readings.append({"name": name, "used": used, "resets_at": ends})
        windows_by_plan[plan] = tracked
        if cloned_readings:
            working.saw(plan, cloned_readings, now_ts)
        if outlook is not None and outlook.used_up_until is not None and outlook.used_up_until >= morning_ts:
            working.said_no(plan, outlook.used_up_until, now_ts)
            blocked_until[plan] = outlook.used_up_until

    return working, windows_by_plan, blocked_until


def _remaining_share(windows: Sequence[_WindowBudget]) -> float | None:
    if not windows:
        return None
    return min(win.remaining for win in windows)


def _blocking_reset(
    windows: Sequence[_WindowBudget],
    estimate: TaskEstimate,
) -> float | None:
    ends = [
        win.resets_at
        for win in windows
        if win.resets_at is not None and win.remaining + _EPS < _share_cost(win, estimate)
    ]
    return min(ends) if ends else None


def _can_afford(windows: Sequence[_WindowBudget], estimate: TaskEstimate) -> bool:
    return all(win.remaining + _EPS >= _share_cost(win, estimate) for win in windows)


def _deduct_plan(
    working: Pacer,
    plan: str,
    windows: list[_WindowBudget],
    estimate: TaskEstimate,
    now_ts: float,
) -> tuple[float | None, float | None]:
    if not windows:
        return None, None
    costs: list[float] = []
    updated_readings: list[dict[str, Any]] = []
    for win in windows:
        cost = _share_cost(win, estimate)
        costs.append(cost)
        win.remaining = max(0.0, win.remaining - cost)
        win.used = min(1.0, win.used + cost)
        updated_readings.append({"name": win.name, "used": win.used, "resets_at": win.resets_at})
    seen_at = now_ts
    known = working._plans.get(plan)
    if isinstance(known, Mapping):
        seen_at = max(now_ts, float(known.get("at") or 0.0))
    working.saw(plan, updated_readings, seen_at)
    return max(costs) if costs else None, _remaining_share(windows)


def _plan_hash(
    morning_target_iso: str,
    not_touched: Sequence[str],
    tasks: Sequence[Mapping[str, Any]],
    items: Sequence[PlanItem],
) -> str:
    prompt_hashes = {
        str(task["id"]): hashlib.sha256(str(task.get("prompt") or "").encode("utf-8")).hexdigest()
        for task in tasks
    }
    payload = {
        "morning_target": morning_target_iso,
        "not_touched": list(not_touched),
        "items": [
            {
                "id": item.id,
                "position": item.position,
                "project": item.project,
                "title": item.title,
                "prompt_sha256": prompt_hashes.get(item.id, ""),
                "assigned_agent": item.assigned_agent,
                "agent_mode": item.agent_mode,
                "sandbox_policy": item.sandbox_policy,
                "auto_approve": item.auto_approve,
                "fit": item.fit,
            }
            for item in items
        ],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def _pick_worker(
    working: Pacer,
    piece: Piece,
    plans: Sequence[str],
    local: Sequence[str],
    windows_by_plan: Mapping[str, list[_WindowBudget]],
    blocked_until: Mapping[str, float],
    estimates_by_agent: Mapping[str, TaskEstimate],
    project: str,
    now_ts: float,
) -> tuple[str | None, Any, bool, float | None, str | None, float | None]:
    """Ask cloned `Pacer.advise` and skip unaffordable plans for this task only."""
    eligible_plans = list(plans)
    skipped_plan: str | None = None
    skipped_reset: float | None = None

    for _ in range(len(plans) + 1):
        advice = working.advise(piece, eligible_plans, local, now_ts)
        worker = advice.worker
        if worker is None or worker not in windows_by_plan:
            return worker, advice, False, advice.until, skipped_plan, skipped_reset

        if worker in blocked_until:
            return worker, advice, True, blocked_until[worker], worker, blocked_until[worker]

        est = estimates_by_agent.get(worker) or resolve_estimate(worker, project)
        if _can_afford(windows_by_plan[worker], est):
            return worker, advice, False, None, None, None

        reset = _blocking_reset(windows_by_plan[worker], est)
        if skipped_plan is None:
            skipped_plan, skipped_reset = worker, reset
        if piece.choice is not None:
            return worker, advice, True, reset, worker, reset

        eligible_plans = [p for p in eligible_plans if p != worker]
        if piece.is_hard and not eligible_plans:
            # Hard work waits rather than falling back to local models when plans cannot afford it.
            return None, advice, True, skipped_reset, skipped_plan, skipped_reset

    advice = working.advise(piece, eligible_plans, local, now_ts)
    return None, advice, True, skipped_reset, skipped_plan, skipped_reset


def plan_shift(
    tasks: Sequence[Mapping[str, Any]],
    pacer: Pacer,
    *,
    plans: Sequence[str] = (),
    local: Sequence[str] = (),
    morning_hour: int = DEFAULT_MORNING_HOUR,
    now: datetime | None = None,
    tz: tzinfo | None = None,
    estimates: Mapping[str | tuple[str, str], TaskEstimate | Mapping[str, Any]] | None = None,
    agent_names: Mapping[str, str] | None = None,
    local_names: Mapping[str, str] | None = None,
) -> ShiftPlan:
    """Build a sequential night-shift plan preview without mutating `pacer`."""
    local_now, target = compute_morning_target(morning_hour, now=now, tz=tz)
    now_ts = local_now.timestamp()
    morning_ts = target.timestamp()
    morning_target_iso = target.isoformat(timespec="seconds")
    morning_label = _clock_label(target)
    available_minutes = max(0.0, (morning_ts - now_ts) / 60.0)
    remaining_minutes = available_minutes

    plan_list = list(dict.fromkeys(plans))
    local_list = list(dict.fromkeys(local))
    local_set = frozenset(local_list)
    names = dict(agent_names or {})
    l_names = dict(local_names or {})

    working, windows_by_plan, blocked_until = _clone_budgets(pacer, plan_list, now_ts, morning_ts)
    not_touched = list(words.NIGHT_NOT_TOUCHED)
    items: list[PlanItem] = []
    fits_count = 0
    waits_count = 0
    total_estimated_minutes = 0.0

    for position, task in enumerate(tasks, start=1):
        task_id = str(task["id"])
        project = str(task["project"])
        title = str(task["title"])
        choice = task.get("preferred_agent") or None
        is_hard = bool(task.get("is_hard", False))
        raw_tried = task.get("tried") or ()
        tried = tuple(str(t) for t in raw_tried) if isinstance(raw_tried, (list, tuple)) else ()
        agent_mode: AgentMode = task.get("agent_mode") or "agent"
        raw_policy = task.get("sandbox_policy")
        if raw_policy is None:
            sandbox_policy: Literal["workspace", "read_only"] = "workspace"
        elif isinstance(raw_policy, str) and raw_policy in _ALLOWED_SANDBOX_POLICIES:
            sandbox_policy = raw_policy  # type: ignore[assignment]
        else:
            raise ValueError(f"Unsupported sandbox_policy: {raw_policy!r}")
        auto_approve = bool(task.get("auto_approve", True))
        piece = Piece(is_hard=is_hard, choice=choice, tried=tried)

        est_map = {
            agent_id: resolve_estimate(agent_id, project, estimates)
            for agent_id in (*plan_list, *local_list, *([choice] if choice else []))
        }
        worker, advice, is_blocked, blocked_at, skipped_plan, skipped_reset = _pick_worker(
            working,
            piece,
            plan_list,
            local_list,
            windows_by_plan,
            blocked_until,
            est_map,
            project,
            now_ts,
        )

        # Explicitly chosen agent not in `plans` or `local` still needs an estimate.
        if worker is not None and worker not in est_map:
            est_map[worker] = resolve_estimate(worker, project, estimates)
        estimate = est_map.get(worker) if worker is not None else TaskEstimate()
        assert estimate is not None
        agent_name = _agent_label(
            worker, local_set=local_set, agent_names=names, local_names=l_names
        )

        if worker is None:
            waits_count += 1
            if advice.plan is not None and advice.until is not None:
                reason_agent = advice.plan
                reason_until = advice.until
            elif skipped_plan is not None:
                reason_agent = skipped_plan
                reason_until = skipped_reset
            else:
                reason_agent = advice.plan
                reason_until = advice.until
            if reason_agent:
                reason = words.night_wait_reset(
                    _agent_label(reason_agent, local_set=local_set, agent_names=names, local_names=l_names),
                    _format_reset(reason_until, local_now, tz),
                )
            else:
                reason = words.NIGHT_WAIT_NO_AGENT
            items.append(
                PlanItem(
                    id=task_id,
                    position=position,
                    project=project,
                    title=title,
                    assigned_agent=None,
                    agent_name="",
                    agent_mode=agent_mode,
                    sandbox_policy=sandbox_policy,
                    auto_approve=auto_approve,
                    fit="waits",
                    reason=reason,
                    estimated_minutes=round(estimate.minutes, 2),
                    estimated_limit_share=None,
                    remaining_share=None,
                    advice_because=advice.because,
                )
            )
            continue

        if is_blocked:
            waits_count += 1
            reason = words.night_wait_reset(
                agent_name,
                _format_reset(blocked_at, local_now, tz),
            )
            items.append(
                PlanItem(
                    id=task_id,
                    position=position,
                    project=project,
                    title=title,
                    assigned_agent=worker,
                    agent_name=agent_name,
                    agent_mode=agent_mode,
                    sandbox_policy=sandbox_policy,
                    auto_approve=auto_approve,
                    fit="waits",
                    reason=reason,
                    estimated_minutes=round(estimate.minutes, 2),
                    estimated_limit_share=None,
                    remaining_share=(
                        _remaining_share(windows_by_plan[worker])
                        if worker in windows_by_plan
                        else None
                    ),
                    advice_because=advice.because,
                )
            )
            continue

        if remaining_minutes + _EPS < estimate.minutes:
            waits_count += 1
            items.append(
                PlanItem(
                    id=task_id,
                    position=position,
                    project=project,
                    title=title,
                    assigned_agent=worker,
                    agent_name=agent_name,
                    agent_mode=agent_mode,
                    sandbox_policy=sandbox_policy,
                    auto_approve=auto_approve,
                    fit="waits",
                    reason=words.night_wait_time(morning_label),
                    estimated_minutes=round(estimate.minutes, 2),
                    estimated_limit_share=None,
                    remaining_share=(
                        _remaining_share(windows_by_plan[worker])
                        if worker in windows_by_plan
                        else None
                    ),
                    advice_because=advice.because,
                )
            )
            continue

        remaining_minutes = max(0.0, remaining_minutes - estimate.minutes)
        total_estimated_minutes += estimate.minutes
        fits_count += 1

        if worker in local_set or worker in _LOCAL_IDS:
            items.append(
                PlanItem(
                    id=task_id,
                    position=position,
                    project=project,
                    title=title,
                    assigned_agent=worker,
                    agent_name=agent_name,
                    agent_mode=agent_mode,
                    sandbox_policy=sandbox_policy,
                    auto_approve=auto_approve,
                    fit="fits",
                    reason=words.NIGHT_FIT_FREE,
                    estimated_minutes=round(estimate.minutes, 2),
                    estimated_limit_share=0.0,
                    remaining_share=None,
                    advice_because=advice.because,
                )
            )
            continue

        if worker in windows_by_plan:
            limit_cost, left_share = _deduct_plan(
                working, worker, windows_by_plan[worker], estimate, now_ts
            )
        else:
            limit_cost, left_share = None, None
        if left_share is not None:
            pct = math.floor(left_share * 100 + _EPS)
            reason = words.night_fit_left(pct)
        else:
            reason = words.NIGHT_FIT_UNKNOWN
        items.append(
            PlanItem(
                id=task_id,
                position=position,
                project=project,
                title=title,
                assigned_agent=worker,
                agent_name=agent_name,
                agent_mode=agent_mode,
                sandbox_policy=sandbox_policy,
                auto_approve=auto_approve,
                fit="fits",
                reason=reason,
                estimated_minutes=round(estimate.minutes, 2),
                estimated_limit_share=round(limit_cost, 4) if limit_cost is not None else None,
                remaining_share=round(left_share, 4) if left_share is not None else None,
                advice_because=advice.because,
            )
        )

    return ShiftPlan(
        plan_hash=_plan_hash(morning_target_iso, not_touched, tasks, items),
        morning_target=morning_target_iso,
        fits_count=fits_count,
        waits_count=waits_count,
        not_touched=not_touched,
        items=items,
        available_minutes=round(available_minutes, 2),
        estimated_minutes=round(total_estimated_minutes, 2),
    )
