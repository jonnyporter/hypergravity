"""Weekly summary builder and append-only event tables (`check_events`, `run_spans`).

All counts come strictly from SQLite facts with zero model calls, praise, points, or streaks.
Both event tables omit foreign keys on `sessions` so deleted sessions keep aggregate counts,
and text fields are scrubbed against freshly loaded project `Values` before storage.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import aiosqlite
from pydantic import BaseModel, Field

from . import words
from .work_details import command_at_stake
from .agents.adapters import ADAPTERS
from .db import Database, utc_now
from .files.hiding import Values, has_secret, without_secrets
from .hyg.words import span
from .outcomes import _merge_shared_values, load_project_values, scrub_with_values

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS check_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    project TEXT NOT NULL,
    check_name TEXT NOT NULL,
    state TEXT NOT NULL,
    failed_count INTEGER NOT NULL DEFAULT 0,
    guard_kind TEXT,
    clear INTEGER NOT NULL DEFAULT 0,
    at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_check_events_project_at
    ON check_events(project, at);

CREATE INDEX IF NOT EXISTS idx_check_events_session_at
    ON check_events(session_id, at);

CREATE TABLE IF NOT EXISTS run_spans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    project TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    wait_seconds REAL NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_run_spans_project_ended
    ON run_spans(project, ended_at);

CREATE INDEX IF NOT EXISTS idx_run_spans_session_ended
    ON run_spans(session_id, ended_at);
"""

_DEFAULT_AGENT_NAMES: dict[str, str] = {
    "local": words.WEEK_LOCAL_AGENT,
    **{spec.id: spec.name for spec in ADAPTERS.values()},
}

_GUARD_LABELS: dict[str, tuple[str, str]] = {
    "removed": ("test removal", "test removals"),
    "test_removed": ("test removal", "test removals"),
    "check_removed": ("removed check", "removed checks"),
    "check_weakened": ("weakened check", "weakened checks"),
    "skipped": ("skipped test", "skipped tests"),
    "test_skipped": ("skipped test", "skipped tests"),
    "emptied": ("emptied test", "emptied tests"),
    "test_emptied": ("emptied test", "emptied tests"),
    "always_true": ("always-true check", "always-true checks"),
    "error_swallowed": ("swallowed error", "swallowed errors"),
}

_MAX_COMMAND_ALLOW_CHARS = 200


@dataclass(frozen=True)
class CheckEventDraft:
    check_name: str
    state: str
    failed_count: int = 0
    guard_kind: str | None = None
    clear: bool = False
    at: str | None = None


class InMainSection(BaseModel):
    sessions: int = 0
    lines_verified: int = 0
    branch: str | None = None
    line: str = ""
    session_ids: list[str] = Field(default_factory=list)


class WaitBlocker(BaseModel):
    kind: Literal["command", "approval", "question"]
    command: str | None = None
    project: str | None = None
    project_name: str | None = None
    wait_seconds: float = 0.0
    count: int = 0
    session_ids: list[str] = Field(default_factory=list)
    can_always_allow: bool = False


class WaitingSection(BaseModel):
    for_you_seconds: float = 0.0
    for_you_session_ids: list[str] = Field(default_factory=list)
    for_you_line: str = ""
    for_agents_seconds: float = 0.0
    for_agents_median_seconds: float | None = None
    for_agents_session_ids: list[str] = Field(default_factory=list)
    for_agents_line: str = ""
    top_blocker: WaitBlocker | None = None
    insight: str | None = None
    session_ids: list[str] = Field(default_factory=list)


class CheckCatch(BaseModel):
    check_name: str
    failures: int = 0
    events: int = 0
    sessions: int = 0
    session_ids: list[str] = Field(default_factory=list)
    line: str = ""


class GuardCatch(BaseModel):
    guard_kind: str
    clear: bool = False
    count: int = 0
    sessions: int = 0
    session_ids: list[str] = Field(default_factory=list)
    line: str = ""


class CaughtSection(BaseModel):
    checks: list[CheckCatch] = Field(default_factory=list)
    guards: list[GuardCatch] = Field(default_factory=list)
    guard_stopped: int = 0
    guard_warned: int = 0
    total_failures: int = 0
    total_runs: int = 0
    line: str = ""
    session_ids: list[str] = Field(default_factory=list)


class ReworkAgentRow(BaseModel):
    agent_id: str
    agent_name: str
    in_main: int = 0
    needed_fixes: int = 0
    undone: int = 0
    in_main_session_ids: list[str] = Field(default_factory=list)
    needed_fixes_session_ids: list[str] = Field(default_factory=list)
    undone_session_ids: list[str] = Field(default_factory=list)
    session_ids: list[str] = Field(default_factory=list)
    line: str = ""


class ReworkSection(BaseModel):
    agents: list[ReworkAgentRow] = Field(default_factory=list)
    total_in_main: int = 0
    total_needed_fixes: int = 0
    total_undone: int = 0
    session_ids: list[str] = Field(default_factory=list)


class SpendAgentRow(BaseModel):
    agent_id: str
    agent_name: str
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cached_percent: int | None = None
    estimated_usd: float | None = None
    is_estimate: bool = True
    has_unpriced: bool = False
    sessions: int = 0
    session_ids: list[str] = Field(default_factory=list)
    line: str = ""


class SpendSection(BaseModel):
    agents: list[SpendAgentRow] = Field(default_factory=list)
    total_tokens_in: int = 0
    total_tokens_cached: int = 0
    total_tokens_out: int = 0
    total_estimated_usd: float | None = None
    session_ids: list[str] = Field(default_factory=list)


class WeekReport(BaseModel):
    days: int = 7
    project: str | None = None
    period_start: str
    period_end: str
    is_empty: bool = True
    empty_line: str = ""
    headings: dict[str, str] = Field(default_factory=dict)
    in_main: InMainSection = Field(default_factory=InMainSection)
    waiting: WaitingSection = Field(default_factory=WaitingSection)
    caught: CaughtSection = Field(default_factory=CaughtSection)
    rework: ReworkSection = Field(default_factory=ReworkSection)
    spend: SpendSection = Field(default_factory=SpendSection)


class WeekItem(BaseModel):
    session_id: str
    title: str
    deleted: bool = False
    project: str = ""
    agent_id: str | None = None
    agent_name: str | None = None
    detail: str = ""
    last_at: str = ""


class WeekItems(BaseModel):
    metric: str
    items: list[WeekItem] = Field(default_factory=list)
    total: int = 0
    limit: int = 200
    offset: int = 0


def _canonical_project(project_path: str | None) -> str:
    if not project_path or not project_path.strip():
        return ""
    return os.path.realpath(project_path)


_QUESTION_FOLDER = re.compile(r"/Questions/[0-9a-f-]{36}$")


def _counted_as(project_path: str | None, own: set[str]) -> str:
    """Work without a project has a folder each time, and counts together."""
    found = _canonical_project(project_path)
    return os.path.dirname(found) if found in own or _QUESTION_FOLDER.search(found) else found


def _normalize_days(days: int) -> int:
    if isinstance(days, bool) or not isinstance(days, int) or days < 1 or days > 365:
        raise ValueError("days must be an integer between 1 and 365")
    return days


def _parse_ts(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _iso_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _in_window(ts: datetime | None, start: datetime, end: datetime) -> bool:
    return ts is not None and start <= ts <= end


def _project_allowed(
    project: str,
    filter_project: str | None,
    allowed_projects: set[str] | None,
) -> bool:
    if filter_project is not None and project != filter_project:
        return False
    if allowed_projects is not None and project not in allowed_projects:
        return False
    return True


def _clean_wait_seconds(value: float) -> float:
    if isinstance(value, bool):
        return 0.0
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        return 0.0
    return round(number, 3)


def _median_span(seconds: float) -> str:
    if seconds >= 60:
        return span(round(seconds / 60.0) * 60)
    return span(seconds)


def _guard_label(kind: str, total: int) -> str:
    pair = _GUARD_LABELS.get(kind)
    if pair is not None:
        return pair[0] if total == 1 else pair[1]
    plain_kind = kind.replace("_", " ").strip() or "test"
    return f"{plain_kind} finding" if total == 1 else f"{plain_kind} findings"


def _format_read_count(tokens: int) -> str:
    value = max(0, int(tokens))
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}".removesuffix(".0") + "M"
    if value >= 100_000:
        return f"{value / 1_000:.0f}K"
    if value >= 1_000:
        return f"{value / 1_000:.1f}".removesuffix(".0") + "K"
    return f"{value:,}"


def _format_cost(usd: float | None, *, is_local: bool) -> str | None:
    if is_local:
        return "$0"
    if usd is None:
        return None
    if usd == 0:
        return "$0"
    if usd < 0.005:
        return "less than $0.01"
    return f"about ${usd:.2f}"


def _ordered_unique(pairs: Sequence[tuple[str, str]]) -> list[str]:
    """Sort session IDs newest-first by timestamp, then ID ascending."""
    latest: dict[str, str] = {}
    for sid, stamp in pairs:
        if sid not in latest or stamp > latest[sid]:
            latest[sid] = stamp
    return [sid for sid, _ in sorted(latest.items(), key=lambda item: (item[1], item[0]), reverse=True)]


async def _prepare_scrubber(
    canonical_project: str,
    extra_folders: Sequence[str],
    nets: Any | None,
    session_id: str | None,
) -> Callable[[str], str]:
    values = await load_project_values(canonical_project, *extra_folders)
    if nets is not None and session_id and callable(getattr(nets, "out_of", None)):
        nets_of = getattr(nets, "_of", None)
        net = nets_of.get(session_id) if isinstance(nets_of, dict) else None
        net_values = getattr(net, "values", None) if net is not None else None
        if isinstance(net_values, Values):
            _merge_shared_values(values, net_values)

    def scrub(text: str) -> str:
        cleaned = scrub_with_values(values, text) or ""
        if nets is not None and session_id and callable(getattr(nets, "out_of", None)):
            cleaned = str(nets.out_of(session_id, cleaned))
        return without_secrets(cleaned)

    return scrub


class WeekStore:
    """Lazy-initialized append-only store for `check_events` and `run_spans`."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._ready_for: str | None = None

    async def ensure_tables(self) -> None:
        target = str(self._db.db_path)
        if self._ready_for == target:
            return

        async def _op() -> None:
            async with self._db._connect() as conn:
                await conn.executescript(_SCHEMA_SQL)
                await self._db._configure_conn(conn)
                await conn.commit()

        await self._db._run_write(_op)
        self._ready_for = target

    async def record_check_events(
        self,
        *,
        session_id: str,
        project: str,
        events: Sequence[CheckEventDraft],
        extra_folders: Sequence[str] = (),
        nets: Any | None = None,
    ) -> list[int]:
        """Append check and `tests_guard` events after scrubbing against fresh project `Values`."""
        if not events:
            return []
        await self.ensure_tables()
        canonical_project = _canonical_project(project)
        scrub = await _prepare_scrubber(canonical_project, extra_folders, nets, session_id)
        now = utc_now()
        rows = [
            (
                session_id,
                canonical_project,
                scrub(event.check_name),
                scrub(event.state),
                max(0, int(event.failed_count)),
                scrub(event.guard_kind) if event.guard_kind is not None else None,
                1 if event.clear else 0,
                event.at or now,
            )
            for event in events
        ]

        async def _op() -> list[int]:
            ids: list[int] = []
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    for row in rows:
                        cur = await conn.execute(
                            """
                            INSERT INTO check_events (
                                session_id, project, check_name, state,
                                failed_count, guard_kind, clear, at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            row,
                        )
                        ids.append(int(cur.lastrowid or 0))
                    await conn.execute("COMMIT")
                    return ids
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        return await self._db._run_write(_op)

    async def record_check_event(
        self,
        *,
        session_id: str,
        project: str,
        check_name: str,
        state: str,
        failed_count: int = 0,
        guard_kind: str | None = None,
        clear: bool = False,
        at: str | None = None,
        extra_folders: Sequence[str] = (),
        nets: Any | None = None,
    ) -> int:
        ids = await self.record_check_events(
            session_id=session_id,
            project=project,
            events=[
                CheckEventDraft(
                    check_name=check_name,
                    state=state,
                    failed_count=failed_count,
                    guard_kind=guard_kind,
                    clear=clear,
                    at=at,
                )
            ],
            extra_folders=extra_folders,
            nets=nets,
        )
        return ids[0]

    async def record_run_span(
        self,
        *,
        session_id: str,
        project: str,
        agent_id: str,
        started_at: str,
        ended_at: str | None = None,
        wait_seconds: float = 0.0,
        outcome: str,
        extra_folders: Sequence[str] = (),
        nets: Any | None = None,
    ) -> int:
        """Append one run's active duration excluding approval and question waits."""
        await self.ensure_tables()
        canonical_project = _canonical_project(project)
        scrub = await _prepare_scrubber(canonical_project, extra_folders, nets, session_id)
        finished = ended_at or utc_now()
        row = (
            session_id,
            canonical_project,
            scrub(agent_id),
            started_at,
            finished,
            _clean_wait_seconds(wait_seconds),
            scrub(outcome),
        )

        async def _op() -> int:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                cur = await conn.execute(
                    """
                    INSERT INTO run_spans (
                        session_id, project, agent_id, started_at, ended_at, wait_seconds, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    row,
                )
                await conn.commit()
                return int(cur.lastrowid or 0)

        return await self._db._run_write(_op)


@dataclass
class _WeekFacts:
    days: int
    filter_project: str | None
    start: datetime
    end: datetime
    names: dict[str, str]
    sessions: dict[str, dict[str, Any]]
    session_projects: dict[str, str]
    in_main_map: dict[str, tuple[str, int, str | None]]
    for_you_waits: dict[str, tuple[float, str]]
    for_agents_waits: dict[str, tuple[float, str]]
    top_blocker: WaitBlocker | None
    blocker_waits: dict[str, tuple[float, str]]
    check_rows: list[dict[str, Any]]
    fix_sessions: dict[str, str]
    undone_sessions: dict[str, str]
    in_main_agent: dict[str, str]
    fix_agent: dict[str, str]
    undone_agent: dict[str, str]
    session_agent: dict[str, str]
    outcome_runs: list[dict[str, Any]]


def _resolve_session_project(
    sid: str,
    sessions: dict[str, dict[str, Any]],
    work_projects: dict[str, str],
    outcome_projects: dict[str, str],
) -> str:
    if proj := work_projects.get(sid):
        return proj
    if sess := sessions.get(sid):
        raw = sess.get("copy_of") or sess.get("workspace_path") or ""
        if raw:
            return _canonical_project(str(raw))
    return outcome_projects.get(sid, "")


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if not raw or not isinstance(raw, str):
        return {}
    try:
        loaded = json.loads(raw)
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


async def _load_week_facts(
    db: Database,
    *,
    days: int,
    path: str | None,
    allowed_projects: set[str] | None,
    now: datetime | None,
    agent_names: Mapping[str, str] | None,
) -> _WeekFacts:
    window_days = _normalize_days(days)
    filter_project = _canonical_project(path) if path and path.strip() else None
    allowed = (
        {_canonical_project(item) for item in allowed_projects if item and item.strip()}
        if allowed_projects is not None
        else None
    )
    end = (now or datetime.now(UTC)).astimezone(UTC)
    start = end - timedelta(days=window_days)
    names = {**_DEFAULT_AGENT_NAMES, **(agent_names or {})}

    store = WeekStore(db)
    await store.ensure_tables()

    async with db._connect() as conn:
        conn.row_factory = aiosqlite.Row
        await db._configure_conn(conn)

        async with conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'session_outcomes'"
        ) as cur:
            has_outcomes = await cur.fetchone() is not None

        async with conn.execute(
            "SELECT id, title, workspace_path, copy_of, agent_id, agent_mode, deleted_at FROM sessions"
        ) as cur:
            sessions = {str(row["id"]): dict(row) for row in await cur.fetchall()}

        async with conn.execute("SELECT path FROM own_folders WHERE NOT is_home") as cur:
            own = {str(row["path"]) for row in await cur.fetchall()}

        async with conn.execute("SELECT session_id, record_json FROM session_work") as cur:
            work_rows = [(str(row["session_id"]), str(row["record_json"])) for row in await cur.fetchall()]

        async with conn.execute("SELECT path, project_json FROM projects") as cur:
            always_allowed_by_project: dict[str, set[str]] = {}
            for row in await cur.fetchall():
                proj_path = _canonical_project(str(row["path"]))
                data = _parse_json_dict(row["project_json"])
                raw_allowed = data.get("always_allowed")
                if isinstance(raw_allowed, list):
                    always_allowed_by_project[proj_path] = {
                        str(cmd) for cmd in raw_allowed if isinstance(cmd, str)
                    }

        async with conn.execute(
            "SELECT DISTINCT session_id FROM rule_runs WHERE owner_kind = 'rule' AND session_id IS NOT NULL"
        ) as cur:
            rule_sessions = {row[0] for row in await cur.fetchall()}
        async with conn.execute(
            "SELECT session_id, tool_name, command, sandboxed, serious, status, created_at, resolved_at FROM approvals"
        ) as cur:
            approval_rows = [dict(row) for row in await cur.fetchall()]

        async with conn.execute(
            "SELECT session_id, status, created_at, resolved_at FROM questions"
        ) as cur:
            question_rows = [dict(row) for row in await cur.fetchall()]

        async with conn.execute(
            "SELECT session_id, asked_json, created_at FROM messages WHERE role = 'user' AND asked_json IS NOT NULL"
        ) as cur:
            asked_rows = [dict(row) for row in await cur.fetchall()]

        async with conn.execute(
            "SELECT id, session_id, project, check_name, state, failed_count, guard_kind, clear, at "
            "FROM check_events ORDER BY at ASC, id ASC"
        ) as cur:
            raw_check_rows = [dict(row) for row in await cur.fetchall()]

        async with conn.execute(
            "SELECT session_id, project, agent_id, started_at, ended_at, wait_seconds, outcome "
            "FROM run_spans ORDER BY ended_at ASC, id ASC"
        ) as cur:
            raw_span_rows = [dict(row) for row in await cur.fetchall()]

        raw_outcome_rows: list[dict[str, Any]] = []
        if has_outcomes:
            async with conn.execute(
                "SELECT rowid, session_id, project_path, agent_id, outcome, tokens_in, tokens_cached, "
                "tokens_out, estimated_usd, landed, reverted, created_at, ended_at "
                "FROM session_outcomes ORDER BY created_at ASC, rowid ASC"
            ) as cur:
                raw_outcome_rows = [dict(row) for row in await cur.fetchall()]

    work_records: dict[str, dict[str, Any]] = {}
    work_projects: dict[str, str] = {}
    for sid, raw_json in work_rows:
        parsed = _parse_json_dict(raw_json)
        work_records[sid] = parsed
        raw_proj = parsed.get("project")
        if isinstance(raw_proj, str) and raw_proj.strip():
            work_projects[sid] = _counted_as(raw_proj, own)

    outcome_projects: dict[str, str] = {}
    for row in raw_outcome_rows:
        proj = _counted_as(str(row["project_path"] or ""), own)
        if proj:
            outcome_projects[str(row["session_id"])] = proj

    session_projects: dict[str, str] = {}
    all_known_sids = set(sessions) | set(work_records) | set(outcome_projects)
    for sid in all_known_sids:
        session_projects[sid] = _counted_as(_resolve_session_project(sid, sessions, work_projects, outcome_projects), own)

    # Filter outcomes in window.
    outcome_runs: list[dict[str, Any]] = []
    undone_sessions: dict[str, str] = {}
    undone_agent: dict[str, str] = {}
    latest_agent: dict[str, tuple[str, str]] = {}
    latest_landed_agent: dict[str, tuple[str, str]] = {}
    outcome_landed_at: dict[str, datetime] = {}
    outcome_runs_by_session: dict[str, list[tuple[datetime, str]]] = {}
    for row in raw_outcome_rows:
        sid = str(row["session_id"])
        proj = _counted_as(str(row["project_path"] or ""), own) or session_projects.get(sid, "")
        session_projects.setdefault(sid, proj)
        if not _project_allowed(proj, filter_project, allowed):
            continue
        stamp_raw = str(row["ended_at"] or row["created_at"] or "")
        stamp = _parse_ts(stamp_raw)
        if not _in_window(stamp, start, end):
            continue
        assert stamp is not None
        iso_stamp = _iso_utc(stamp)
        agent_id = str(row["agent_id"] or "local")
        if row["reverted"] or row["outcome"] == "reverted":
            if sid not in undone_sessions or iso_stamp > undone_sessions[sid]:
                undone_sessions[sid] = iso_stamp
                undone_agent[sid] = agent_id
            continue
        outcome_runs.append({**row, "project": proj, "stamp_iso": iso_stamp, "stamp_dt": stamp})
        outcome_runs_by_session.setdefault(sid, []).append((stamp, agent_id))
        if sid not in latest_agent or iso_stamp >= latest_agent[sid][0]:
            latest_agent[sid] = (iso_stamp, agent_id)
        if row["landed"]:
            if sid not in outcome_landed_at or stamp > outcome_landed_at[sid]:
                outcome_landed_at[sid] = stamp
            if sid not in latest_landed_agent or iso_stamp >= latest_landed_agent[sid][0]:
                latest_landed_agent[sid] = (iso_stamp, agent_id)

    # Determine landed sessions from session_work and outcome-only records.
    in_main_map: dict[str, tuple[str, int, str | None]] = {}
    for sid, record in work_records.items():
        proj = session_projects.get(sid, "")
        if not _project_allowed(proj, filter_project, allowed):
            continue
        facts = record.get("facts")
        if not isinstance(facts, dict):
            continue
        landed = facts.get("landed")
        if not isinstance(landed, dict) or landed.get("state") != "arrived" or facts.get("open_files"):
            continue
        landed_dt = _parse_ts(landed.get("at"))
        if landed_dt is None:
            landed_dt = outcome_landed_at.get(sid)
        if not _in_window(landed_dt, start, end):
            continue
        assert landed_dt is not None
        lines = max(0, int(landed.get("lines") or 0))
        raw_target = facts.get("target")
        branch = str(raw_target).strip() if isinstance(raw_target, str) and raw_target.strip() else None
        in_main_map[sid] = (_iso_utc(landed_dt), lines, branch)

    for sid, landed_dt in outcome_landed_at.items():
        if sid in in_main_map:
            continue
        record = work_records.get(sid)
        if record is not None:
            facts = record.get("facts")
            if isinstance(facts, dict):
                if facts.get("open_files"):
                    continue
                landed = facts.get("landed")
                if isinstance(landed, dict):
                    if landed.get("state") in ("lost", "unclear", "open"):
                        continue
                    if _parse_ts(landed.get("at")) is not None:
                        # Prefer authoritative session_work landing timestamp when present.
                        continue
        in_main_map[sid] = (_iso_utc(landed_dt), 0, None)

    # Approval and question waits.
    for_you_waits: dict[str, tuple[float, str]] = {}
    command_groups: dict[tuple[str, str], dict[str, Any]] = {}
    approval_fallback_wait = 0.0
    approval_fallback_count = 0
    approval_fallback_sids: dict[str, tuple[float, str]] = {}
    question_wait = 0.0
    question_count = 0
    question_sids: dict[str, tuple[float, str]] = {}

    def add_wait(target: dict[str, tuple[float, str]], sid: str, seconds: float, iso_stamp: str) -> None:
        prev_sec, prev_at = target.get(sid, (0.0, ""))
        target[sid] = (prev_sec + seconds, max(prev_at, iso_stamp))

    for row in approval_rows:
        sid = str(row["session_id"])
        proj = session_projects.get(sid, "")
        if not _project_allowed(proj, filter_project, allowed):
            continue
        status = str(row["status"] or "")
        created_dt = _parse_ts(row["created_at"])
        if created_dt is None:
            continue
        if status in ("approved", "rejected"):
            end_dt = _parse_ts(row["resolved_at"])
            if not _in_window(end_dt, start, end):
                continue
        elif status == "pending":
            if not _in_window(created_dt, start, end):
                continue
            end_dt = end
        else:
            continue
        assert end_dt is not None
        seconds = max(0.0, (end_dt - created_dt).total_seconds())
        iso_stamp = _iso_utc(end_dt)
        add_wait(for_you_waits, sid, seconds, iso_stamp)
        raw_command = row.get("command")
        if row.get("tool_name") == "run_command" and isinstance(raw_command, str) and raw_command.strip():
            group = command_groups.setdefault(
                (proj, raw_command),
                {"wait": 0.0, "count": 0, "sessions": {}, "eligible": True},
            )
            group["wait"] += seconds
            group["count"] += 1
            if row.get("sandboxed") != 1 or row["serious"] or sid in rule_sessions:
                group["eligible"] = False
            add_wait(group["sessions"], sid, seconds, iso_stamp)
        else:
            approval_fallback_wait += seconds
            approval_fallback_count += 1
            add_wait(approval_fallback_sids, sid, seconds, iso_stamp)

    for row in question_rows:
        sid = str(row["session_id"])
        proj = session_projects.get(sid, "")
        if not _project_allowed(proj, filter_project, allowed):
            continue
        status = str(row["status"] or "")
        created_dt = _parse_ts(row["created_at"])
        if created_dt is None:
            continue
        if status == "answered":
            end_dt = _parse_ts(row["resolved_at"])
            if not _in_window(end_dt, start, end):
                continue
        elif status == "pending":
            if not _in_window(created_dt, start, end):
                continue
            end_dt = end
        else:
            continue
        assert end_dt is not None
        seconds = max(0.0, (end_dt - created_dt).total_seconds())
        iso_stamp = _iso_utc(end_dt)
        add_wait(for_you_waits, sid, seconds, iso_stamp)
        question_wait += seconds
        question_count += 1
        add_wait(question_sids, sid, seconds, iso_stamp)

    candidates: list[tuple[float, int, str]] = []
    best_cmd: tuple[tuple[str, str], dict[str, Any]] | None = None
    if command_groups:
        best_cmd = min(
            command_groups.items(),
            key=lambda item: (-item[1]["wait"], -len(item[1]["sessions"]), item[0][1]),
        )
        candidates.append((float(best_cmd[1]["wait"]), 0, "command"))
    if approval_fallback_sids:
        candidates.append((approval_fallback_wait, 1, "approval"))
    if question_sids:
        candidates.append((question_wait, 2, "question"))

    top_blocker: WaitBlocker | None = None
    blocker_waits: dict[str, tuple[float, str]] = {}
    if candidates:
        _, _, winner = min(candidates, key=lambda item: (-item[0], item[1]))
        if winner == "command" and best_cmd is not None:
            (proj, cmd), group = best_cmd
            blocker_waits = group["sessions"]
            extra_folders = tuple(
                dict.fromkeys(
                    str(folder)
                    for sid in blocker_waits
                    if (sess := sessions.get(sid)) is not None
                    for folder in (sess.get("workspace_path"), sess.get("copy_of"))
                    if folder and os.path.isdir(str(folder))
                )
            )
            values = await load_project_values(proj, *extra_folders)
            scrubbed_cmd = scrub_with_values(values, cmd) or ""
            is_clean = (
                scrubbed_cmd == cmd
                and "(hidden:" not in scrubbed_cmd
                and not has_secret(cmd)
            )
            is_single_line = (
                cmd.strip() == cmd
                and "\n" not in cmd
                and "\r" not in cmd
                and len(cmd) <= _MAX_COMMAND_ALLOW_CHARS
            )
            already_allowed = cmd in always_allowed_by_project.get(proj, set())
            all_untainted = all(
                not work_records.get(sid, {}).get("tainted_by") for sid in blocker_waits
            )
            all_writable_mode = all(
                sid in sessions and str(sessions[sid].get("agent_mode") or "") not in ("ask", "plan")
                for sid in blocker_waits
            )
            project_name = Path(proj).name if proj else None
            top_blocker = WaitBlocker(
                kind="command",
                command=scrubbed_cmd or None,
                project=proj or None,
                project_name=project_name or None,
                wait_seconds=round(float(group["wait"]), 3),
                count=int(group["count"]),
                session_ids=_ordered_unique([(sid, stamp) for sid, (_, stamp) in blocker_waits.items()]),
                can_always_allow=bool(
                    proj
                    and is_clean
                    and is_single_line
                    and not already_allowed
                    and group["eligible"]
                    and all_untainted
                    and all_writable_mode
                    and not await asyncio.to_thread(
                        lambda: any(command_at_stake(cmd, folder) for folder in {proj, *extra_folders})
                    )
                ),
            )
        elif winner == "approval":
            blocker_waits = approval_fallback_sids
            top_blocker = WaitBlocker(
                kind="approval",
                wait_seconds=round(float(approval_fallback_wait), 3),
                count=approval_fallback_count,
                session_ids=_ordered_unique([(sid, stamp) for sid, (_, stamp) in blocker_waits.items()]),
                can_always_allow=False,
            )
        else:
            blocker_waits = question_sids
            top_blocker = WaitBlocker(
                kind="question",
                wait_seconds=round(float(question_wait), 3),
                count=question_count,
                session_ids=_ordered_unique([(sid, stamp) for sid, (_, stamp) in blocker_waits.items()]),
                can_always_allow=False,
            )

    # Agent active wait spans excluding approvals and questions.
    for_agents_waits: dict[str, tuple[float, str]] = {}
    span_agent: dict[str, tuple[str, str]] = {}
    spans_by_session: dict[str, list[tuple[datetime, str]]] = {}
    for row in raw_span_rows:
        sid = str(row["session_id"])
        proj = _counted_as(str(row["project"] or ""), own) or session_projects.get(sid, "")
        session_projects.setdefault(sid, proj)
        if not _project_allowed(proj, filter_project, allowed):
            continue
        end_dt = _parse_ts(row["ended_at"]) or _parse_ts(row["started_at"])
        if not _in_window(end_dt, start, end):
            continue
        assert end_dt is not None
        iso_stamp = _iso_utc(end_dt)
        add_wait(for_agents_waits, sid, _clean_wait_seconds(float(row["wait_seconds"] or 0.0)), iso_stamp)
        agent_id = str(row["agent_id"] or "local")
        spans_by_session.setdefault(sid, []).append((end_dt, agent_id))
        if sid not in span_agent or iso_stamp >= span_agent[sid][0]:
            span_agent[sid] = (iso_stamp, agent_id)

    # Check and tests_guard events in window.
    check_rows: list[dict[str, Any]] = []
    earliest_fail_by_check: dict[tuple[str, str], datetime] = {}
    passed_by_check: dict[tuple[str, str], list[datetime]] = {}
    for row in raw_check_rows:
        sid = str(row["session_id"])
        proj = _counted_as(str(row["project"] or ""), own) or session_projects.get(sid, "")
        session_projects.setdefault(sid, proj)
        if not _project_allowed(proj, filter_project, allowed):
            continue
        at_dt = _parse_ts(row["at"])
        if not _in_window(at_dt, start, end):
            continue
        assert at_dt is not None
        iso_stamp = _iso_utc(at_dt)
        check_rows.append({**row, "project": proj, "at_iso": iso_stamp, "at_dt": at_dt})
        if row["guard_kind"] is not None:
            continue
        key = (sid, str(row["check_name"]))
        if row["state"] == "failed":
            prev = earliest_fail_by_check.get(key)
            if prev is None or at_dt < prev:
                earliest_fail_by_check[key] = at_dt
        elif row["state"] == "passed":
            passed_by_check.setdefault(key, []).append(at_dt)

    # Follow-up fix detection from explicit fix prompts and same-check fail-then-pass sequences.
    explicit_fixes: dict[str, datetime] = {}
    for row in asked_rows:
        sid = str(row["session_id"])
        proj = session_projects.get(sid, "")
        if not _project_allowed(proj, filter_project, allowed):
            continue
        asked = _parse_json_dict(row["asked_json"])
        if asked.get("do") not in ("fix_checks", "fix_clash"):
            continue
        created_dt = _parse_ts(row["created_at"])
        if not _in_window(created_dt, start, end):
            continue
        assert created_dt is not None
        prev_dt = explicit_fixes.get(sid)
        if prev_dt is None or created_dt > prev_dt:
            explicit_fixes[sid] = created_dt

    inferred_fixes: dict[str, tuple[datetime, datetime]] = {}
    for (sid, check_name), fail_dt in earliest_fail_by_check.items():
        later_passes = [ts for ts in passed_by_check.get((sid, check_name), ()) if ts > fail_dt]
        if not later_passes:
            continue
        pass_dt = max(later_passes)
        prev_pair = inferred_fixes.get(sid)
        if prev_pair is None or pass_dt > prev_pair[1]:
            inferred_fixes[sid] = (fail_dt, pass_dt)

    for entries in outcome_runs_by_session.values():
        entries.sort(key=lambda item: item[0])
    for entries in spans_by_session.values():
        entries.sort(key=lambda item: item[0])

    def first_agent_after(
        entries: list[tuple[datetime, str]],
        after: datetime,
        *,
        inclusive: bool,
    ) -> str | None:
        for ts, aid in entries:
            if (ts >= after) if inclusive else (ts > after):
                return aid
        return None

    fix_sessions: dict[str, str] = {}
    fix_agent: dict[str, str] = {}
    for sid in set(explicit_fixes) | set(inferred_fixes):
        exp_dt = explicit_fixes.get(sid)
        inf_pair = inferred_fixes.get(sid)
        if exp_dt is not None and (inf_pair is None or exp_dt >= inf_pair[1]):
            fix_sessions[sid] = _iso_utc(exp_dt)
            lookup_after, inclusive = exp_dt, True
        else:
            assert inf_pair is not None
            fix_sessions[sid] = _iso_utc(inf_pair[1])
            lookup_after, inclusive = inf_pair[0], False
        resolved = (
            first_agent_after(outcome_runs_by_session.get(sid, []), lookup_after, inclusive=inclusive)
            or first_agent_after(spans_by_session.get(sid, []), lookup_after, inclusive=inclusive)
            or (str(sessions[sid]["agent_id"]) if sid in sessions and sessions[sid].get("agent_id") else None)
            or (latest_agent[sid][1] if sid in latest_agent else None)
            or (span_agent[sid][1] if sid in span_agent else None)
            or "local"
        )
        fix_agent[sid] = resolved

    # Resolve per-metric agent attribution so switched sessions credit each agent honestly.
    in_main_agent: dict[str, str] = {}
    for sid in in_main_map:
        in_main_agent[sid] = (
            latest_landed_agent[sid][1]
            if sid in latest_landed_agent
            else latest_agent[sid][1]
            if sid in latest_agent
            else span_agent[sid][1]
            if sid in span_agent
            else str(sessions[sid]["agent_id"])
            if sid in sessions and sessions[sid].get("agent_id")
            else "local"
        )

    session_agent: dict[str, str] = {}
    all_known_agent_sids = set(in_main_map) | set(fix_sessions) | set(undone_sessions)
    for sid in all_known_agent_sids:
        if sid in in_main_agent:
            session_agent[sid] = in_main_agent[sid]
        elif sid in fix_agent:
            session_agent[sid] = fix_agent[sid]
        elif sid in undone_agent:
            session_agent[sid] = undone_agent[sid]
        elif sid in latest_agent:
            session_agent[sid] = latest_agent[sid][1]
        elif sid in span_agent:
            session_agent[sid] = span_agent[sid][1]
        elif (sess := sessions.get(sid)) is not None and sess.get("agent_id"):
            session_agent[sid] = str(sess["agent_id"])
        else:
            session_agent[sid] = "local"

    return _WeekFacts(
        days=window_days,
        filter_project=filter_project,
        start=start,
        end=end,
        names=names,
        sessions=sessions,
        session_projects=session_projects,
        in_main_map=in_main_map,
        for_you_waits=for_you_waits,
        for_agents_waits=for_agents_waits,
        top_blocker=top_blocker,
        blocker_waits=blocker_waits,
        check_rows=check_rows,
        fix_sessions=fix_sessions,
        undone_sessions=undone_sessions,
        in_main_agent=in_main_agent,
        fix_agent=fix_agent,
        undone_agent=undone_agent,
        session_agent=session_agent,
        outcome_runs=outcome_runs,
    )


def _build_in_main(facts: _WeekFacts) -> InMainSection:
    if not facts.in_main_map:
        return InMainSection()
    branches = {branch for _, _, branch in facts.in_main_map.values() if branch}
    branch = next(iter(branches)) if len(branches) == 1 else None
    lines_verified = sum(lines for _, lines, _ in facts.in_main_map.values())
    session_ids = _ordered_unique([(sid, at) for sid, (at, _, _) in facts.in_main_map.items()])
    return InMainSection(
        sessions=len(session_ids),
        lines_verified=lines_verified,
        branch=branch,
        line=words.week_in_main(len(session_ids), lines_verified, branch),
        session_ids=session_ids,
    )


def _build_waiting(facts: _WeekFacts) -> WaitingSection:
    for_you_seconds = round(sum(sec for sec, _ in facts.for_you_waits.values()), 3)
    for_you_ids = _ordered_unique([(sid, stamp) for sid, (_, stamp) in facts.for_you_waits.items()])
    for_agents_seconds = round(sum(sec for sec, _ in facts.for_agents_waits.values()), 3)
    for_agents_ids = _ordered_unique([(sid, stamp) for sid, (_, stamp) in facts.for_agents_waits.items()])
    median_sec: float | None = None
    if facts.for_agents_waits:
        median_sec = round(float(statistics.median(sec for sec, _ in facts.for_agents_waits.values())), 3)

    blocker = facts.top_blocker
    for_you_line = ""
    insight: str | None = None
    if facts.for_you_waits:
        duration_text = span(for_you_seconds)
        if blocker is not None and blocker.kind == "command" and blocker.command:
            insight = words.week_waited_for_you(
                duration_text,
                blocker.command,
                blocker.project_name,
                ask_allow=blocker.can_always_allow,
            )
        else:
            insight = words.week_waited_for_you(duration_text)
        for_you_line = insight

    for_agents_line = ""
    if facts.for_agents_waits:
        median_text = _median_span(median_sec) if median_sec is not None else None
        for_agents_line = words.week_waited_for_agents(span(for_agents_seconds), median_text)

    combined_pairs = [
        *((sid, stamp) for sid, (_, stamp) in facts.for_you_waits.items()),
        *((sid, stamp) for sid, (_, stamp) in facts.for_agents_waits.items()),
    ]
    return WaitingSection(
        for_you_seconds=for_you_seconds,
        for_you_session_ids=for_you_ids,
        for_you_line=for_you_line,
        for_agents_seconds=for_agents_seconds,
        for_agents_median_seconds=median_sec,
        for_agents_session_ids=for_agents_ids,
        for_agents_line=for_agents_line,
        top_blocker=blocker,
        insight=insight,
        session_ids=_ordered_unique(combined_pairs),
    )


def _build_caught(facts: _WeekFacts) -> CaughtSection:
    check_groups: dict[str, dict[str, Any]] = {}
    guard_groups: dict[tuple[str, bool], dict[str, Any]] = {}
    total_runs = 0
    guard_stopped = 0
    guard_warned = 0
    all_pairs: list[tuple[str, str]] = []

    for row in facts.check_rows:
        sid = str(row["session_id"])
        stamp = str(row["at_iso"])
        guard_kind = row["guard_kind"]
        if guard_kind is not None:
            is_clear = bool(row["clear"])
            if is_clear:
                guard_stopped += 1
            else:
                guard_warned += 1
            key = (str(guard_kind), is_clear)
            group = guard_groups.setdefault(key, {"count": 0, "pairs": []})
            group["count"] += 1
            group["pairs"].append((sid, stamp))
            all_pairs.append((sid, stamp))
            continue

        total_runs += 1
        if row["state"] != "failed":
            continue
        name = str(row["check_name"])
        failures = max(1, int(row["failed_count"] or 0))
        group = check_groups.setdefault(name, {"failures": 0, "events": 0, "pairs": []})
        group["failures"] += failures
        group["events"] += 1
        group["pairs"].append((sid, stamp))
        all_pairs.append((sid, stamp))

    checks: list[CheckCatch] = []
    for name, group in sorted(
        check_groups.items(),
        key=lambda item: (-item[1]["failures"], -len({sid for sid, _ in item[1]["pairs"]}), item[0].lower()),
    ):
        sids = _ordered_unique(group["pairs"])
        checks.append(
            CheckCatch(
                check_name=name,
                failures=int(group["failures"]),
                events=int(group["events"]),
                sessions=len(sids),
                session_ids=sids,
                line=words.week_check_caught(name, int(group["failures"]), len(sids)),
            )
        )

    guards: list[GuardCatch] = []
    for (kind, is_clear), group in sorted(
        guard_groups.items(),
        key=lambda item: (-int(item[0][1]), -item[1]["count"], item[0][0].lower()),
    ):
        sids = _ordered_unique(group["pairs"])
        label = _guard_label(kind, int(group["count"]))
        guards.append(
            GuardCatch(
                guard_kind=kind,
                clear=is_clear,
                count=int(group["count"]),
                sessions=len(sids),
                session_ids=sids,
                line=words.week_guard_caught(int(group["count"]), label, stopped=is_clear),
            )
        )

    parts: list[str] = []
    if checks:
        parts.extend(item.line for item in checks[:2])
        if len(checks) > 2:
            parts.append(words.and_more(len(checks) - 2, ""))
    stopped_guards = [item for item in guards if item.clear]
    if len(stopped_guards) == 1:
        parts.append(stopped_guards[0].line)
    elif len(stopped_guards) > 1:
        total_stopped = sum(item.count for item in stopped_guards)
        parts.append(words.week_guard_caught(total_stopped, "test checks", stopped=True))
    elif not parts and guard_warned:
        label = "test change" if guard_warned == 1 else "test changes"
        parts.append(words.week_guard_caught(guard_warned, label, stopped=False))

    return CaughtSection(
        checks=checks,
        guards=guards,
        guard_stopped=guard_stopped,
        guard_warned=guard_warned,
        total_failures=sum(item.failures for item in checks),
        total_runs=total_runs,
        line=", ".join(parts),
        session_ids=_ordered_unique(all_pairs),
    )


def _build_rework(facts: _WeekFacts) -> ReworkSection:
    by_agent: dict[str, dict[str, list[tuple[str, str]]]] = {}

    def bucket(agent_id: str) -> dict[str, list[tuple[str, str]]]:
        return by_agent.setdefault(agent_id, {"in_main": [], "fixes": [], "undone": []})

    for sid, (at, _, _) in facts.in_main_map.items():
        bucket(facts.in_main_agent[sid])["in_main"].append((sid, at))
    for sid, at in facts.fix_sessions.items():
        bucket(facts.fix_agent[sid])["fixes"].append((sid, at))
    for sid, at in facts.undone_sessions.items():
        bucket(facts.undone_agent[sid])["undone"].append((sid, at))

    rows: list[ReworkAgentRow] = []
    all_pairs: list[tuple[str, str]] = []
    for agent_id, data in by_agent.items():
        in_main_ids = _ordered_unique(data["in_main"])
        fix_ids = _ordered_unique(data["fixes"])
        undone_ids = _ordered_unique(data["undone"])
        union_pairs = [*data["in_main"], *data["fixes"], *data["undone"]]
        all_pairs.extend(union_pairs)
        name = facts.names.get(agent_id, agent_id)
        rows.append(
            ReworkAgentRow(
                agent_id=agent_id,
                agent_name=name,
                in_main=len(in_main_ids),
                needed_fixes=len(fix_ids),
                undone=len(undone_ids),
                in_main_session_ids=in_main_ids,
                needed_fixes_session_ids=fix_ids,
                undone_session_ids=undone_ids,
                session_ids=_ordered_unique(union_pairs),
                line=words.week_rework_agent(name, len(in_main_ids), len(fix_ids), len(undone_ids)),
            )
        )

    rows.sort(key=lambda row: (-row.in_main, -row.needed_fixes, -row.undone, row.agent_name.lower()))
    return ReworkSection(
        agents=rows,
        total_in_main=sum(row.in_main for row in rows),
        total_needed_fixes=sum(row.needed_fixes for row in rows),
        total_undone=sum(row.undone for row in rows),
        session_ids=_ordered_unique(all_pairs),
    )


def _build_spend(facts: _WeekFacts) -> SpendSection:
    by_agent: dict[str, dict[str, Any]] = {}
    all_pairs: list[tuple[str, str]] = []

    for row in facts.outcome_runs:
        agent_id = str(row["agent_id"] or "local")
        sid = str(row["session_id"])
        stamp = str(row["stamp_iso"])
        all_pairs.append((sid, stamp))
        entry = by_agent.setdefault(
            agent_id,
            {
                "tokens_in": 0,
                "tokens_cached": 0,
                "tokens_out": 0,
                "usd": 0.0,
                "any_usd": False,
                "has_unpriced": False,
                "pairs": [],
            },
        )
        entry["pairs"].append((sid, stamp))
        if row["tokens_in"] is not None:
            entry["tokens_in"] += max(0, int(row["tokens_in"]))
        if row["tokens_cached"] is not None:
            entry["tokens_cached"] += max(0, int(row["tokens_cached"]))
        if row["tokens_out"] is not None:
            entry["tokens_out"] += max(0, int(row["tokens_out"]))
        if agent_id != "local":
            if row["estimated_usd"] is not None:
                entry["usd"] += float(row["estimated_usd"])
                entry["any_usd"] = True
            else:
                entry["has_unpriced"] = True

    rows: list[SpendAgentRow] = []
    total_in = 0
    total_cached = 0
    total_out = 0
    total_usd = 0.0
    any_non_local_usd = False
    has_non_local = False

    for agent_id, entry in by_agent.items():
        is_local = agent_id == "local"
        t_in = int(entry["tokens_in"])
        t_cached = min(t_in, int(entry["tokens_cached"]))
        t_out = int(entry["tokens_out"])
        total_in += t_in
        total_cached += t_cached
        total_out += t_out
        if is_local:
            usd: float | None = 0.0
        else:
            has_non_local = True
            if entry["any_usd"]:
                usd = round(float(entry["usd"]), 4)
                total_usd += float(entry["usd"])
                any_non_local_usd = True
            else:
                usd = None
        cached_pct = max(0, min(100, int(round(100.0 * t_cached / t_in)))) if t_in > 0 else None
        read_label = _format_read_count(t_in) if t_in > 0 else None
        cost_label = _format_cost(usd, is_local=is_local)
        sids = _ordered_unique(entry["pairs"])
        name = facts.names.get(agent_id, agent_id)
        rows.append(
            SpendAgentRow(
                agent_id=agent_id,
                agent_name=name,
                tokens_in=t_in,
                tokens_cached=t_cached,
                tokens_out=t_out,
                cached_percent=cached_pct,
                estimated_usd=usd,
                is_estimate=not is_local,
                has_unpriced=bool(entry["has_unpriced"]),
                sessions=len(sids),
                session_ids=sids,
                line=words.week_spend_agent(name, read_label, cached_pct, cost_label),
            )
        )

    rows.sort(
        key=lambda row: (
            -(row.estimated_usd if row.estimated_usd is not None else -1.0),
            -row.tokens_in,
            row.agent_name.lower(),
        )
    )
    if not rows:
        summary_usd: float | None = None
    elif not has_non_local:
        summary_usd = 0.0
    elif any_non_local_usd:
        summary_usd = round(total_usd, 4)
    else:
        summary_usd = None

    return SpendSection(
        agents=rows,
        total_tokens_in=total_in,
        total_tokens_cached=total_cached,
        total_tokens_out=total_out,
        total_estimated_usd=summary_usd,
        session_ids=_ordered_unique(all_pairs),
    )


async def build_week_report(
    db: Database,
    *,
    days: int = 7,
    path: str | None = None,
    allowed_projects: set[str] | None = None,
    now: datetime | None = None,
    agent_names: Mapping[str, str] | None = None,
) -> WeekReport:
    """Build the 5-section weekly summary deterministically from SQLite facts."""
    facts = await _load_week_facts(
        db,
        days=days,
        path=path,
        allowed_projects=allowed_projects,
        now=now,
        agent_names=agent_names,
    )
    in_main = _build_in_main(facts)
    waiting = _build_waiting(facts)
    caught = _build_caught(facts)
    rework = _build_rework(facts)
    spend = _build_spend(facts)

    is_empty = (
        in_main.sessions == 0
        and not waiting.for_you_session_ids
        and not waiting.for_agents_session_ids
        and not caught.checks
        and caught.guard_stopped == 0
        and caught.guard_warned == 0
        and not rework.agents
        and not spend.agents
    )
    return WeekReport(
        days=facts.days,
        project=facts.filter_project,
        period_start=_iso_utc(facts.start),
        period_end=_iso_utc(facts.end),
        is_empty=is_empty,
        empty_line=words.week_empty(facts.days),
        headings={
            "in_main": words.WEEK_IN_MAIN,
            "waiting": words.WEEK_WAITING,
            "caught": words.WEEK_CAUGHT,
            "rework": words.WEEK_REWORK,
            "spend": words.WEEK_SPENT,
        },
        in_main=in_main,
        waiting=waiting,
        caught=caught,
        rework=rework,
        spend=spend,
    )


def _item_for(
    facts: _WeekFacts,
    sid: str,
    detail: str,
    last_at: str,
    *,
    agent_id: str | None = None,
) -> WeekItem:
    sess = facts.sessions.get(sid)
    deleted = sess is None or sess.get("deleted_at") is not None
    title = words.DELETED_SESSION if deleted else str(sess["title"])
    resolved_agent = agent_id or facts.session_agent.get(sid)
    if resolved_agent is None and sess is not None and sess.get("agent_id"):
        resolved_agent = str(sess["agent_id"])
    return WeekItem(
        session_id=sid,
        title=title,
        deleted=deleted,
        project=facts.session_projects.get(sid, ""),
        agent_id=resolved_agent,
        agent_name=facts.names.get(resolved_agent, resolved_agent) if resolved_agent else None,
        detail=detail,
        last_at=last_at,
    )


def _session_spend_map(facts: _WeekFacts, *, agent_id: str | None = None) -> dict[str, dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for row in facts.outcome_runs:
        row_agent = str(row["agent_id"] or "local")
        if agent_id is not None and row_agent != agent_id:
            continue
        sid = str(row["session_id"])
        stamp = str(row["stamp_iso"])
        entry = grouped.setdefault(
            sid,
            {
                "agent_id": row_agent,
                "tokens_in": 0,
                "usd": 0.0,
                "any_usd": False,
                "all_local": True,
                "last_at": stamp,
            },
        )
        entry["agent_id"] = row_agent
        entry["last_at"] = max(entry["last_at"], stamp)
        if row["tokens_in"] is not None:
            entry["tokens_in"] += max(0, int(row["tokens_in"]))
        if row_agent != "local":
            entry["all_local"] = False
            if row["estimated_usd"] is not None:
                entry["usd"] += float(row["estimated_usd"])
                entry["any_usd"] = True
    return grouped


def _session_check_map(
    facts: _WeekFacts,
    *,
    check_name: str | None = None,
    guard_clear: bool | None = None,
) -> dict[str, dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for row in facts.check_rows:
        is_guard = row["guard_kind"] is not None
        if check_name is not None:
            if is_guard or row["state"] != "failed" or str(row["check_name"]) != check_name:
                continue
        elif guard_clear is not None:
            if not is_guard or bool(row["clear"]) != guard_clear:
                continue
        else:
            if not is_guard and row["state"] != "failed":
                continue
        sid = str(row["session_id"])
        stamp = str(row["at_iso"])
        entry = grouped.setdefault(
            sid,
            {"failures": 0, "guards_stopped": 0, "guards_warned": 0, "last_at": stamp},
        )
        entry["last_at"] = max(entry["last_at"], stamp)
        if is_guard:
            if bool(row["clear"]):
                entry["guards_stopped"] += 1
            else:
                entry["guards_warned"] += 1
        else:
            entry["failures"] += max(1, int(row["failed_count"] or 0))
    return grouped


def _collect_items(facts: _WeekFacts, metric: str) -> list[WeekItem]:
    items: list[WeekItem] = []

    if metric == "in_main":
        for sid, (at, lines, branch) in facts.in_main_map.items():
            detail = words.week_item_lines(lines) if lines > 0 else words.week_item_in_main(branch)
            items.append(_item_for(facts, sid, detail, at))
        return items

    if metric in ("waiting", "waiting_you", "waiting_for_you", "waiting_agents", "waiting_for_agents", "blocker", "top_blocker"):
        if metric in ("waiting_you", "waiting_for_you"):
            source = facts.for_you_waits
        elif metric in ("waiting_agents", "waiting_for_agents"):
            source = facts.for_agents_waits
        elif metric in ("blocker", "top_blocker"):
            source = facts.blocker_waits
        else:
            source = {}
            for sid, (sec, stamp) in facts.for_you_waits.items():
                source[sid] = (sec, stamp)
            for sid, (sec, stamp) in facts.for_agents_waits.items():
                prev_sec, prev_stamp = source.get(sid, (0.0, ""))
                source[sid] = (prev_sec + sec, max(prev_stamp, stamp))
        for sid, (sec, stamp) in source.items():
            items.append(_item_for(facts, sid, words.week_item_waited(span(sec)), stamp))
        return items

    if metric == "caught":
        for sid, entry in _session_check_map(facts).items():
            parts: list[str] = []
            if entry["failures"]:
                parts.append(f"{words.count(entry['failures'], 'check failure')}")
            if entry["guards_stopped"]:
                label = "test check" if entry["guards_stopped"] == 1 else "test checks"
                parts.append(words.week_item_guard(entry["guards_stopped"], label, stopped=True))
            if entry["guards_warned"]:
                label = "test change" if entry["guards_warned"] == 1 else "test changes"
                parts.append(words.week_item_guard(entry["guards_warned"], label, stopped=False))
            items.append(_item_for(facts, sid, ", ".join(parts), entry["last_at"]))
        return items

    if metric in ("guard", "guard_stopped"):
        for sid, entry in _session_check_map(facts, guard_clear=True).items():
            label = "test check" if entry["guards_stopped"] == 1 else "test checks"
            detail = words.week_item_guard(entry["guards_stopped"], label, stopped=True)
            items.append(_item_for(facts, sid, detail, entry["last_at"]))
        return items

    if metric == "guard_warned":
        for sid, entry in _session_check_map(facts, guard_clear=False).items():
            label = "test change" if entry["guards_warned"] == 1 else "test changes"
            detail = words.week_item_guard(entry["guards_warned"], label, stopped=False)
            items.append(_item_for(facts, sid, detail, entry["last_at"]))
        return items

    if metric.startswith("check:"):
        target_name = metric.split(":", 1)[1]
        if not target_name:
            raise ValueError(f"Unknown week metric: {metric}")
        for sid, entry in _session_check_map(facts, check_name=target_name).items():
            items.append(
                _item_for(facts, sid, words.week_item_check_failed(target_name, entry["failures"]), entry["last_at"])
            )
        return items

    if metric == "rework" or metric.startswith(("rework:", "in_main:", "fixes:", "undone:")):
        if metric == "rework":
            mode, target_agent = "rework", None
        else:
            mode, target_agent = metric.split(":", 1)
            if not target_agent:
                raise ValueError(f"Unknown week metric: {metric}")
        candidate_sids = set(facts.in_main_map) | set(facts.fix_sessions) | set(facts.undone_sessions)
        for sid in candidate_sids:
            has_main = sid in facts.in_main_map and (
                target_agent is None or facts.in_main_agent[sid] == target_agent
            )
            has_fix = sid in facts.fix_sessions and (
                target_agent is None or facts.fix_agent[sid] == target_agent
            )
            has_undone = sid in facts.undone_sessions and (
                target_agent is None or facts.undone_agent[sid] == target_agent
            )
            if mode == "in_main" and not has_main:
                continue
            if mode == "fixes" and not has_fix:
                continue
            if mode == "undone" and not has_undone:
                continue
            if not (has_main or has_fix or has_undone):
                continue
            stamps = [
                stamp
                for flag, stamp in (
                    (has_main, facts.in_main_map[sid][0] if has_main else ""),
                    (has_fix, facts.fix_sessions.get(sid, "")),
                    (has_undone, facts.undone_sessions.get(sid, "")),
                )
                if flag
            ]
            item_agent = target_agent or (
                facts.in_main_agent[sid]
                if has_main
                else facts.fix_agent[sid]
                if has_fix
                else facts.undone_agent[sid]
            )
            detail = words.week_item_rework(has_main, has_fix, has_undone)
            items.append(_item_for(facts, sid, detail, max(stamps), agent_id=item_agent))
        return items

    if metric == "spend" or metric.startswith("spend:"):
        target_agent = None if metric == "spend" else metric.split(":", 1)[1]
        if metric.startswith("spend:") and not target_agent:
            raise ValueError(f"Unknown week metric: {metric}")
        for sid, entry in _session_spend_map(facts, agent_id=target_agent).items():
            is_local = bool(entry["all_local"])
            usd: float | None = 0.0 if is_local else (round(entry["usd"], 4) if entry["any_usd"] else None)
            read_label = _format_read_count(entry["tokens_in"]) if entry["tokens_in"] > 0 else None
            detail = words.week_item_spend(read_label, _format_cost(usd, is_local=is_local))
            items.append(_item_for(facts, sid, detail, entry["last_at"], agent_id=entry["agent_id"]))
        return items

    raise ValueError(f"Unknown week metric: {metric}")


async def list_week_items(
    db: Database,
    metric: str,
    *,
    days: int = 7,
    path: str | None = None,
    allowed_projects: set[str] | None = None,
    now: datetime | None = None,
    agent_names: Mapping[str, str] | None = None,
    limit: int = 200,
    offset: int = 0,
) -> WeekItems:
    """List contributing sessions behind a weekly summary metric."""
    cleaned_metric = (metric or "").strip()
    if not cleaned_metric:
        raise ValueError("metric is required")
    facts = await _load_week_facts(
        db,
        days=days,
        path=path,
        allowed_projects=allowed_projects,
        now=now,
        agent_names=agent_names,
    )
    items = _collect_items(facts, cleaned_metric)
    items.sort(key=lambda item: (item.last_at, item.session_id), reverse=True)
    page_limit = max(1, min(200, int(limit)))
    page_offset = max(0, int(offset))
    return WeekItems(
        metric=cleaned_metric,
        items=items[page_offset : page_offset + page_limit],
        total=len(items),
        limit=page_limit,
        offset=page_offset,
    )
