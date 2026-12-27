"""Deterministic morning report builder for night shift (zero model calls).

Aggregates SQLite queue rows, `session_work` engine facts, `projects` check choices, and
`session_outcomes` cost rows into the shape expected by `GET /api/night/report`, scrubbing all
free-text fields with fresh project `Values`, session `Nets`, and secret-pattern redaction.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from . import i18n, words
from .db import Database, utc_now
from .files.hiding import Values
from .files.net import Nets, combine_values, get_global_values
from .night_store import (
    NightNotFoundError,
    NightStore,
    _scrub_text_with,
)
from .projects import Project
from .work import WorkRecord, active_guard_findings, test_notice


class ReadyReportItem(BaseModel):
    task_id: str
    session_id: str | None = None
    title: str
    proof: str


class NeedsYouReportItem(BaseModel):
    task_id: str
    session_id: str | None = None
    title: str
    question: str
    why: str


class NotDoneReportItem(BaseModel):
    task_id: str
    session_id: str | None = None
    title: str
    reason: str


class AgentCostItem(BaseModel):
    agent_id: str
    tasks: int
    estimated_usd: float


class ReportCost(BaseModel):
    duration_seconds: int
    local_tasks: int
    estimated_usd: float
    by_agent: list[AgentCostItem] = Field(default_factory=list)


class NightReport(BaseModel):
    shift_id: str
    is_unread: bool
    ended_at: str | None = None
    stop_reason: str | None = None
    ready: list[ReadyReportItem] = Field(default_factory=list)
    needs_you: list[NeedsYouReportItem] = Field(default_factory=list)
    not_done: list[NotDoneReportItem] = Field(default_factory=list)
    cost: ReportCost


def _parse_iso(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


async def _load_work_records(db: Database, session_ids: Sequence[str]) -> dict[str, WorkRecord]:
    if not session_ids:
        return {}
    unique = list(dict.fromkeys(session_ids))
    marks = ", ".join("?" for _ in unique)
    found: dict[str, WorkRecord] = {}
    async with db._connect() as conn:
        await db._configure_conn(conn)
        async with conn.execute(
            f"SELECT session_id, record_json FROM session_work WHERE session_id IN ({marks})",
            unique,
        ) as cur:
            rows = await cur.fetchall()
    for sid, raw_json in rows:
        with suppress(ValueError):
            found[str(sid)] = WorkRecord.model_validate_json(str(raw_json))
    return found


async def _load_projects(db: Database, project_paths: Sequence[str]) -> dict[str, Project]:
    if not project_paths:
        return {}
    unique = list(dict.fromkeys(project_paths))
    marks = ", ".join("?" for _ in unique)
    found: dict[str, Project] = {}
    async with db._connect() as conn:
        await db._configure_conn(conn)
        async with conn.execute(
            f"SELECT path, project_json FROM projects WHERE path IN ({marks})",
            unique,
        ) as cur:
            rows = await cur.fetchall()
    for path, raw_json in rows:
        with suppress(ValueError):
            found[str(path)] = Project.model_validate_json(str(raw_json))
    return found


async def _load_session_agents(db: Database, session_ids: Sequence[str]) -> dict[str, str]:
    if not session_ids:
        return {}
    unique = list(dict.fromkeys(session_ids))
    marks = ", ".join("?" for _ in unique)
    async with db._connect() as conn:
        await db._configure_conn(conn)
        async with conn.execute(
            f"SELECT id, agent_id FROM sessions WHERE id IN ({marks})",
            unique,
        ) as cur:
            return {str(sid): str(agent_id or "local") for sid, agent_id in await cur.fetchall()}


async def _load_outcomes(
    db: Database,
    session_ids: Sequence[str],
) -> tuple[dict[str, float], dict[str, str], float]:
    """Return `(usd_by_session, agent_by_session, total_duration_seconds)` if `session_outcomes` exists."""
    if not session_ids:
        return {}, {}, 0.0
    unique = list(dict.fromkeys(session_ids))
    marks = ", ".join("?" for _ in unique)
    async with db._connect() as conn:
        await db._configure_conn(conn)
        async with conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'session_outcomes'"
        ) as cur:
            if await cur.fetchone() is None:
                return {}, {}, 0.0
        try:
            async with conn.execute(
                f"""
                SELECT session_id, agent_id,
                       SUM(COALESCE(estimated_usd, 0.0)),
                       SUM(COALESCE(duration_seconds, 0.0)),
                       COUNT(estimated_usd)
                FROM session_outcomes
                WHERE session_id IN ({marks}) AND outcome != 'reverted'
                GROUP BY session_id, agent_id
                """,
                unique,
            ) as cur:
                rows = await cur.fetchall()
        except sqlite3.OperationalError:
            return {}, {}, 0.0
    usd_by_session: dict[str, float] = {}
    agent_by_session: dict[str, str] = {}
    total_duration = 0.0
    for sid, agent_id, usd_sum, dur_sum, usd_count in rows:
        key = str(sid)
        if usd_count:
            usd_by_session[key] = usd_by_session.get(key, 0.0) + float(usd_sum or 0.0)
        if agent_id:
            agent_by_session[key] = str(agent_id)
        total_duration += float(dur_sum or 0.0)
    return usd_by_session, agent_by_session, total_duration


def _collect_net_values(nets: Nets | None, session_ids: Sequence[str]) -> list[Values]:
    if nets is None or not session_ids:
        return []
    net_map = getattr(nets, "_of", None)
    if not isinstance(net_map, Mapping):
        return []
    collected: list[Values] = []
    for sid in session_ids:
        net = net_map.get(sid)
        if net is None:
            continue
        look = getattr(net, "look", None)
        if callable(look):
            look()
        vals = getattr(net, "values", None)
        if isinstance(vals, Values):
            collected.append(vals)
    return collected


def _proof_for(record: WorkRecord | None, project: Project | None) -> str:
    if record is None:
        return words.NIGHT_NO_CHANGES
    facts = record.facts
    if facts is None:
        return words.changed(len(record.touched)) if record.touched else words.NIGHT_NO_CHANGES
    if not facts.is_repo:
        return words.changed(facts.files) if facts.files else words.NIGHT_NO_CHANGES
    if facts.files <= 0:
        return words.NIGHT_NO_CHANGES
    parts = [words.night_diff_counts(facts.added, facts.removed)]
    chosen = project.checks if project is not None else []
    if findings := active_guard_findings(record):
        parts.append(test_notice(findings))
    elif chosen:
        chosen_ids = {check.id for check in chosen}
        tree = facts.tree
        results = {
            res.check: res
            for res in facts.results
            if res.check in chosen_ids and bool(tree and res.tree == tree)
        }
        if len(results) == len(chosen_ids) and all(res.state == "passed" for res in results.values()):
            passed_total = sum(res.passed if res.is_counted else 1 for res in results.values())
            parts.append(words.checks_passed(passed_total))
        else:
            parts.append(words.NIGHT_CHECKS_NOT_RUN)
    else:
        parts.append(words.NIGHT_NO_CHECKS_CHOSEN)
    if facts.clash is None:
        parts.append(words.NIGHT_CLASH_UNKNOWN)
    elif facts.clash:
        parts.append(words.NIGHT_HAS_CLASH)
    else:
        parts.append(words.NIGHT_NO_CLASH)
    return i18n.joined(parts)


async def build_morning_report(
    store: NightStore,
    shift_id: str,
    *,
    nets: Nets | None = None,
    extra_values: Values | None = None,
    persist: bool = True,
) -> NightReport:
    """Build and optionally persist a deterministic, scrubbed morning report for `shift_id`."""
    shift = await store.get_shift(shift_id)
    if shift is None:
        raise NightNotFoundError(f"Night shift not found: {shift_id}")
    tasks = await store.list_tasks(shift_id=shift_id)
    effective_nets = nets if nets is not None else store.nets

    project_paths = list(dict.fromkeys(str(t["project"]) for t in tasks if t.get("project")))
    session_ids = list(dict.fromkeys(str(t["session_id"]) for t in tasks if t.get("session_id")))
    scrub_folders: list[str] = []
    for task in tasks:
        if task.get("copy_path"):
            scrub_folders.append(str(task["copy_path"]))
        if task.get("project"):
            scrub_folders.append(str(task["project"]))
    clean_folders = list(dict.fromkeys(os.path.realpath(p) for p in scrub_folders if os.path.isdir(p)))

    if effective_nets is not None:
        for task in tasks:
            sid = task.get("session_id")
            if not sid:
                continue
            task_folders = [
                str(p)
                for p in (task.get("copy_path"), task.get("project"))
                if p and os.path.isdir(str(p))
            ]
            if task_folders:
                await store.watch_session(str(sid), task_folders, effective_nets)

    project_values = await store.project_values(clean_folders)
    combined = combine_values(
        project_values,
        *_collect_net_values(effective_nets, session_ids),
        get_global_values(),
        extra_values,
    )

    def scrub(text: str) -> str:
        return _scrub_text_with(text, combined, nets=effective_nets, session_ids=session_ids)

    work_by_session = await _load_work_records(store.db, session_ids)
    projects_by_path = await _load_projects(store.db, project_paths)
    session_agents = await _load_session_agents(store.db, session_ids)
    usd_by_session, outcome_agents, outcome_duration = await _load_outcomes(
        store.db,
        session_ids,
    )

    labels: dict[str, Any] = {}

    def remember(key: str, text: str) -> str:
        clean = scrub(text)
        if data := i18n.recipe(text, clean):
            labels[key] = data
        return clean

    clean_stop_reason = remember("stop", shift["stop_reason"]) if shift.get("stop_reason") else None
    ready: list[ReadyReportItem] = []
    needs_you: list[NeedsYouReportItem] = []
    not_done: list[NotDoneReportItem] = []

    local_tasks = 0
    total_estimated_usd = 0.0
    by_agent_counts: dict[str, int] = {}
    by_agent_usd: dict[str, float] = {}

    for task in tasks:
        task_id = str(task["id"])
        sid = str(task["session_id"]) if task.get("session_id") else None
        title = scrub(str(task.get("title") or ""))
        state = str(task["state"])
        project = str(task.get("project") or "")

        if state == "ready":
            proof = remember(task_id, _proof_for(work_by_session.get(sid) if sid else None, projects_by_path.get(project)))
            ready.append(ReadyReportItem(task_id=task_id, session_id=sid, title=title, proof=proof))
        elif state == "needs_you":
            raw_question = task.get("pending_text") or task.get("outcome_reason") or words.NIGHT_NEEDS_REVIEW
            why = str(task.get("pending_kind") or "stopped")
            needs_you.append(
                NeedsYouReportItem(
                    task_id=task_id,
                    session_id=sid,
                    title=title,
                    question=remember(task_id, raw_question),
                    why=why,
                )
            )
        else:
            raw_reason = (
                task.get("outcome_reason")
                or task.get("defer_reason")
                or shift.get("stop_reason")
                or words.NIGHT_NOT_STARTED
            )
            not_done.append(
                NotDoneReportItem(
                    task_id=task_id,
                    session_id=sid,
                    title=title,
                    reason=remember(task_id, raw_reason),
                )
            )

        attempted = sid is not None or state in ("ready", "needs_you")
        if not attempted:
            continue
        agent_id = (
            (session_agents.get(sid) if sid else None)
            or (outcome_agents.get(sid) if sid else None)
            or (str(task["assigned_agent"]) if task.get("assigned_agent") else None)
            or (str(task["preferred_agent"]) if task.get("preferred_agent") else None)
            or "local"
        )
        if agent_id == "local":
            local_tasks += 1
            continue
        task_usd = (
            usd_by_session[sid]
            if sid and sid in usd_by_session
            else float(task["cost_usd"])
            if task.get("cost_usd") is not None
            else 0.0
        )
        by_agent_counts[agent_id] = by_agent_counts.get(agent_id, 0) + 1
        by_agent_usd[agent_id] = by_agent_usd.get(agent_id, 0.0) + task_usd
        total_estimated_usd += task_usd

    start_dt = _parse_iso(shift.get("started_at"))
    end_dt = _parse_iso(shift.get("ended_at")) or _parse_iso(utc_now())
    if start_dt is not None and end_dt is not None:
        duration_seconds = int(max(0, round((end_dt - start_dt).total_seconds())))
    else:
        duration_seconds = int(max(0, round(outcome_duration)))

    by_agent = [
        AgentCostItem(
            agent_id=agent_id,
            tasks=by_agent_counts[agent_id],
            estimated_usd=round(by_agent_usd[agent_id], 2),
        )
        for agent_id in sorted(by_agent_counts)
    ]

    report = NightReport(
        shift_id=shift_id,
        is_unread=not bool(shift.get("report_seen")),
        ended_at=shift.get("ended_at"),
        stop_reason=clean_stop_reason,
        ready=ready,
        needs_you=needs_you,
        not_done=not_done,
        cost=ReportCost(
            duration_seconds=duration_seconds,
            local_tasks=local_tasks,
            estimated_usd=round(total_estimated_usd, 2),
            by_agent=by_agent,
        ),
    )

    if persist:
        await store.update_shift(
            shift_id,
            report_json={**report.model_dump(), "_labels": labels},
            extra_values=combined,
            project_folders=clean_folders,
        )
    return report


async def load_morning_report(
    store: NightStore,
    shift_id: str | None = None,
    *,
    nets: Nets | None = None,
) -> NightReport | None:
    """Return the persisted morning report for `shift_id` (or latest), rebuilding if missing."""
    shift = (
        await store.get_shift(shift_id)
        if shift_id is not None
        else await store.get_last_report_shift() or await store.get_current_shift()
    )
    if shift is None:
        return None
    raw = shift.get("report_json")
    if raw:
        with suppress(ValueError):
            data = json.loads(str(raw))
            if isinstance(data, dict):
                data["is_unread"] = not bool(shift.get("report_seen"))
                report = NightReport.model_validate(data)
                labels = data.get("_labels", {})
                if not isinstance(labels, dict):
                    labels = {}
                if report.stop_reason:
                    report.stop_reason = i18n.label(report.stop_reason, labels.get("stop"))
                for done in report.ready:
                    saved = labels.get(done.task_id)
                    if saved:
                        done.proof = i18n.render(saved, done.proof)
                    else:
                        done.proof = i18n.listed(i18n.label(part) for part in done.proof.split(", "))
                for pending in report.needs_you:
                    pending.question = i18n.render(labels.get(pending.task_id), pending.question)
                for task in report.not_done:
                    task.reason = i18n.label(task.reason, labels.get(task.task_id))
                return report
    return await build_morning_report(store, str(shift["id"]), nets=nets, persist=False)
