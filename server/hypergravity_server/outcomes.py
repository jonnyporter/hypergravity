"""Outcome records and API-equivalent cost ledger for finished agent runs.

Every write goes through `Database._run_write()` so SQLite writes stay serialized under
`Database._write_lock`, and text fields are scrubbed against freshly loaded project `Values`
before storage. `session_outcomes` intentionally has no foreign key on `sessions` so deleted
sessions keep aggregate counts.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import stat
import statistics
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import aiosqlite
from pydantic import BaseModel, Field

from . import words
from .db import Database, utc_now
from .files import text as texts
from .files.hiding import Values, looks_secret, without_secrets

if TYPE_CHECKING:
    from .agents.turn import AgentTurn, Ending

logger = logging.getLogger(__name__)

# Same cap as `files/where.py` and `files/net.py`.
_LARGEST_SECRET_BYTES = 256 * 1024
_MOST_SECRET_FOLDERS = 40
_IS_ELSEWHERE = 0x40000000
_RECORD_TIMEOUT_SECONDS = 8.0
_DATE_SUFFIX_RE = re.compile(r"(?:-\d{8}|-\d{4}-\d{2}-\d{2}|@\d{8})$")
_DEFAULT_MODEL_IDS = frozenset({"", "default"})

# API-equivalent USD per 1M tokens: (input, cached_input, output).
# Unknown model IDs return `None` rather than guessing a price.
_RATES_PER_MILLION: dict[str, tuple[float, float, float]] = {
    # Claude
    "opus": (5.0, 0.5, 25.0),
    "sonnet": (3.0, 0.3, 15.0),
    "haiku": (1.0, 0.1, 5.0),
    "claude-opus-4-6": (5.0, 0.5, 25.0),
    "claude-opus-4-5": (5.0, 0.5, 25.0),
    "claude-opus-4-1": (15.0, 1.5, 75.0),
    "claude-opus-4": (15.0, 1.5, 75.0),
    "claude-sonnet-4-6": (3.0, 0.3, 15.0),
    "claude-sonnet-4-5": (3.0, 0.3, 15.0),
    "claude-sonnet-4": (3.0, 0.3, 15.0),
    "claude-haiku-4-5": (1.0, 0.1, 5.0),
    "claude-3-7-sonnet": (3.0, 0.3, 15.0),
    "claude-3-5-sonnet": (3.0, 0.3, 15.0),
    "claude-3-5-haiku": (0.8, 0.08, 4.0),
    "claude-3-opus": (15.0, 1.5, 75.0),
    # Codex / OpenAI
    "gpt-5-codex": (1.25, 0.125, 10.0),
    "gpt-5": (1.25, 0.125, 10.0),
    "gpt-5-mini": (0.25, 0.025, 2.0),
    "gpt-5-nano": (0.05, 0.005, 0.4),
    "codex-mini": (1.5, 0.375, 6.0),
    "o3": (2.0, 0.5, 8.0),
    "o4-mini": (1.1, 0.275, 4.4),
    "gpt-4.1": (2.0, 0.5, 8.0),
    "gpt-4.1-mini": (0.4, 0.1, 1.6),
    "gpt-4o": (2.5, 1.25, 10.0),
    "gpt-4o-mini": (0.15, 0.075, 0.6),
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS session_outcomes (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    run_id TEXT,
    project_path TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    model_id TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL,
    detail TEXT,
    tokens_in INTEGER,
    tokens_cached INTEGER,
    tokens_out INTEGER,
    estimated_usd REAL,
    duration_seconds REAL,
    landed INTEGER NOT NULL DEFAULT 0,
    reverted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    ended_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_session_outcomes_project_agent
    ON session_outcomes(project_path, agent_id, created_at);

CREATE INDEX IF NOT EXISTS idx_session_outcomes_session
    ON session_outcomes(session_id, created_at);

CREATE UNIQUE INDEX IF NOT EXISTS uq_session_outcomes_run
    ON session_outcomes(run_id) WHERE run_id IS NOT NULL;
"""


class AgentRecord(BaseModel):
    sessions: int = 0
    landed: int = 0
    median_minutes: int | None = None
    median_five_hour_share: float | None = None
    median_weekly_share: float | None = None
    median_rounds: int | None = None
    undone: int = 0


class ModelCost(BaseModel):
    model_id: str
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    estimated_usd: float | None = None
    is_estimate: bool = True


class DailyCost(BaseModel):
    day: str
    tokens_out: int = 0
    tokens_cached: int = 0
    by_model: list[ModelCost] = Field(default_factory=list)
    tokens_in: int = 0
    estimated_usd: float | None = None


class AgentCost(BaseModel):
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    estimated_usd: float | None = None
    is_estimate: bool = True
    by_day: list[DailyCost] = Field(default_factory=list)


class OutcomeRunRow(BaseModel):
    session_id: str
    title: str
    deleted: bool
    agent_id: str
    model_id: str
    project_path: str
    rounds: int
    landed: bool
    undone: bool
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    estimated_usd: float | None = None
    duration_seconds: float | None = None
    last_at: str
    outcome: str


class OutcomeRuns(BaseModel):
    runs: list[OutcomeRunRow]
    total: int
    limit: int
    offset: int


def estimate_cost_usd(
    agent_id: str,
    model_id: str | None,
    tokens_in: int | None,
    tokens_cached: int | None,
    tokens_out: int | None,
) -> float | None:
    """Estimate API-equivalent USD cost using the static rate table.

    Local models always report 0.0; unknown models or missing token counts return None.
    """
    if agent_id == "local":
        return 0.0
    if tokens_in is None or tokens_out is None:
        return None
    normalized = (model_id or "").strip().lower()
    if not normalized:
        return None
    rates = _RATES_PER_MILLION.get(normalized)
    if rates is None:
        rates = _RATES_PER_MILLION.get(_DATE_SUFFIX_RE.sub("", normalized))
    if rates is None:
        return None
    in_rate, cached_rate, out_rate = rates
    total_in = max(0, int(tokens_in))
    cached = max(0, min(total_in, int(tokens_cached or 0)))
    uncached = total_in - cached
    out_count = max(0, int(tokens_out))
    usd = (uncached * in_rate + cached * cached_rate + out_count * out_rate) / 1_000_000
    return round(usd, 6)


def _merge_shared_values(values: Values, shared: Values | None) -> None:
    if shared is None:
        return
    if hasattr(shared, "snapshot_with_version"):
        _, entries = shared.snapshot_with_version()
    else:
        entries = dict(shared._names)
    if not entries:
        return
    before = len(values._names)
    for piece, name in entries.items():
        values._names.setdefault(piece, name)
    if len(values._names) > before:
        values._longest_first = sorted(values._names, key=len, reverse=True)


def _learn_secret_file(values: Values, seen: set[str], path: str) -> None:
    real = os.path.realpath(path)
    if real in seen:
        return
    try:
        found = os.stat(real)
        if not stat.S_ISREG(found.st_mode) or found.st_size > _LARGEST_SECRET_BYTES:
            return
        if found.st_flags & _IS_ELSEWHERE:
            return
        with open(real, "rb") as file:
            data = file.read(_LARGEST_SECRET_BYTES)
        seen.add(real)
        values.learn(real, texts.read(data)[0])
    except (OSError, texts.NotText):
        return


def _scan_dir_secrets(values: Values, seen: set[str], folders: Sequence[str]) -> None:
    for folder in folders:
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if looks_secret(entry.name):
                        _learn_secret_file(values, seen, entry.path)
        except OSError:
            continue


async def load_project_values(*folders: str) -> Values:
    """Freshly load secret values from project files via `files_with_keys`."""
    # Imported here because `files.net` and `files.where` import `git_work`, which imports `agents`.
    from pathlib import Path

    from .files.net import get_global_values
    from .files.where import files_with_keys
    from .git_run import ask

    values = Values()
    _merge_shared_values(values, get_global_values())
    home = Path.home().resolve()
    seen_roots: set[str] = set()
    seen_files: set[str] = set()
    scan_dirs: list[str] = []

    for raw in folders:
        if not raw:
            continue
        folder = os.path.realpath(raw)
        if not os.path.isdir(folder):
            continue
        scan_dirs.append(folder)
        top = await ask(folder, "rev-parse", "--show-toplevel")
        root = os.path.realpath(top or folder)
        if root in seen_roots:
            continue
        seen_roots.add(root)
        scan_dirs.append(root)
        # Never walk the whole home folder when it has no Git repository.
        if top is None and home.is_relative_to(Path(root)):
            continue
        try:
            kept = await files_with_keys(root)
        except (OSError, ValueError):
            continue
        rel_paths = kept.paths
        abs_paths = [os.path.join(root, rel) for rel in rel_paths]
        for rel in rel_paths[:_MOST_SECRET_FOLDERS]:
            parent = os.path.dirname(os.path.join(root, rel))
            if parent:
                scan_dirs.append(parent)
        await asyncio.to_thread(_learn_all, values, seen_files, abs_paths)

    unique_dirs = list(dict.fromkeys(scan_dirs))
    await asyncio.to_thread(_scan_dir_secrets, values, seen_files, unique_dirs)
    return values


def _learn_all(values: Values, seen: set[str], paths: Sequence[str]) -> None:
    for path in paths:
        _learn_secret_file(values, seen, path)


def scrub_with_values(values: Values, text: str | None) -> str | None:
    if text is None or not text:
        return text
    return without_secrets(values.out_of(text))


def _canonical_project(project_path: str) -> str:
    return os.path.realpath(project_path) if project_path else ""


def _add_opt(left: int | None, right: int | None) -> int | None:
    if left is None and right is None:
        return None
    return max(0, int(left or 0)) + max(0, int(right or 0))


def _clean_opt_int(value: int | None) -> int | None:
    if value is None:
        return None
    return max(0, int(value))


def _choose_model_id(existing: str, incoming: str) -> str:
    if incoming and incoming not in _DEFAULT_MODEL_IDS:
        return incoming
    if existing and existing not in _DEFAULT_MODEL_IDS:
        return existing
    return incoming or existing


def _duration_seconds(started_at: str | None, ended_at: str | None) -> float | None:
    if not started_at or not ended_at:
        return None
    try:
        start = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        end = datetime.fromisoformat(ended_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    return round(max(0.0, (end - start).total_seconds()), 3)


def _cutoff_iso(days: int | None) -> str | None:
    if days is None:
        return None
    return (datetime.now(UTC) - timedelta(days=max(0, int(days)))).strftime("%Y-%m-%dT%H:%M:%SZ")


def _where_clause(
    *,
    agent_id: str | None,
    project_path: str | set[str] | None,
    days: int | None,
    runs_only: bool = False,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if runs_only:
        clauses.append("outcome != 'reverted'")
    if agent_id:
        clauses.append("agent_id = ?")
        params.append(agent_id)
    if isinstance(project_path, set):
        marks = ", ".join("?" for _ in project_path)
        clauses.append(f"project_path IN ({marks})" if marks else "0")
        params.extend(sorted(project_path))
    elif project_path:
        clauses.append("project_path = ?")
        params.append(_canonical_project(project_path))
    if (cutoff := _cutoff_iso(days)) is not None:
        clauses.append("created_at >= ?")
        params.append(cutoff)
    return (f"WHERE {' AND '.join(clauses)}" if clauses else ""), params


class Outcomes:
    """Lazy-initialized outcome and token ledger backed by `session_outcomes`."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._ready_for: str | None = None

    async def _ensure_table(self) -> None:
        target = str(self._db.db_path)
        if self._ready_for == target:
            return

        async def _op() -> None:
            async with self._db._connect() as conn:
                await conn.executescript(_SCHEMA_SQL)
                async with conn.execute("PRAGMA table_info(session_outcomes)") as cur:
                    columns = {row[1] for row in await cur.fetchall()}
                for column in ("five_hour_share", "weekly_share"):
                    if column not in columns:
                        await conn.execute(f"ALTER TABLE session_outcomes ADD COLUMN {column} REAL")
                await self._db._configure_conn(conn)
                await conn.commit()

        await self._db._run_write(_op)
        self._ready_for = target

    async def record_usage(
        self,
        *,
        session_id: str,
        run_id: str,
        project_path: str,
        agent_id: str,
        model_id: str | None,
        outcome: str = "completed",
        detail: str | None = None,
        tokens_in: int | None = None,
        tokens_cached: int | None = None,
        tokens_out: int | None = None,
        extra_folders: Sequence[str] = (),
    ) -> None:
        """Accumulate usage counts for a run, scrubbing text against fresh project `Values`."""
        await self._ensure_table()
        canonical_project = _canonical_project(project_path)
        raw_model = (model_id or "").strip()
        values = await load_project_values(canonical_project, *extra_folders)
        clean_model = scrub_with_values(values, raw_model) or ""
        clean_detail = scrub_with_values(values, detail)
        add_in = _clean_opt_int(tokens_in)
        add_cached = _clean_opt_int(tokens_cached)
        if add_in is not None and add_cached is not None and add_cached > add_in:
            add_cached = add_in
        add_out = _clean_opt_int(tokens_out)
        now = utc_now()

        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT * FROM session_outcomes WHERE run_id = ?", (run_id,)
                    ) as cur:
                        existing = await cur.fetchone()
                    if existing is None:
                        usd = estimate_cost_usd(agent_id, raw_model, add_in, add_cached, add_out)
                        await conn.execute(
                            """
                            INSERT INTO session_outcomes (
                                id, session_id, run_id, project_path, agent_id, model_id,
                                outcome, detail, tokens_in, tokens_cached, tokens_out,
                                estimated_usd, duration_seconds, landed, reverted, created_at, ended_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, 0, ?, ?)
                            """,
                            (
                                uuid.uuid4().hex,
                                session_id,
                                run_id,
                                canonical_project,
                                agent_id,
                                clean_model,
                                outcome,
                                clean_detail,
                                add_in,
                                add_cached,
                                add_out,
                                usd,
                                now,
                                now,
                            ),
                        )
                    else:
                        new_in = _add_opt(existing["tokens_in"], add_in)
                        new_cached = _add_opt(existing["tokens_cached"], add_cached)
                        new_out = _add_opt(existing["tokens_out"], add_out)
                        if new_in is not None and new_cached is not None and new_cached > new_in:
                            new_cached = new_in
                        effective_model = _choose_model_id(str(existing["model_id"] or ""), clean_model)
                        rate_model = (
                            raw_model
                            if raw_model and raw_model not in _DEFAULT_MODEL_IDS
                            else effective_model
                        )
                        usd = estimate_cost_usd(agent_id, rate_model, new_in, new_cached, new_out)
                        is_finalized = existing["duration_seconds"] is not None
                        next_outcome = str(existing["outcome"]) if is_finalized else outcome
                        next_detail = (
                            existing["detail"]
                            if is_finalized
                            else (
                                clean_detail
                                if clean_detail is not None
                                else (existing["detail"] if existing["outcome"] == outcome else None)
                            )
                        )
                        next_ended = str(existing["ended_at"] or now) if is_finalized else now
                        await conn.execute(
                            """
                            UPDATE session_outcomes
                            SET project_path = ?, agent_id = ?, model_id = ?, outcome = ?,
                                detail = ?, tokens_in = ?, tokens_cached = ?, tokens_out = ?,
                                estimated_usd = ?, ended_at = ?
                            WHERE run_id = ?
                            """,
                            (
                                canonical_project,
                                agent_id,
                                effective_model,
                                next_outcome,
                                next_detail,
                                new_in,
                                new_cached,
                                new_out,
                                usd,
                                next_ended,
                                run_id,
                            ),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._db._run_write(_op)

    async def finish_run(
        self,
        *,
        session_id: str,
        run_id: str,
        project_path: str,
        agent_id: str,
        model_id: str | None,
        outcome: str,
        detail: str | None = None,
        started_at: str | None = None,
        ended_at: str | None = None,
        tokens_in: int | None = None,
        tokens_cached: int | None = None,
        tokens_out: int | None = None,
        five_hour_share: float | None = None,
        weekly_share: float | None = None,
        extra_folders: Sequence[str] = (),
    ) -> None:
        """Finalize a run's outcome, duration, and cost in `session_outcomes`."""
        await self._ensure_table()
        canonical_project = _canonical_project(project_path)
        raw_model = (model_id or "").strip()
        add_in = _clean_opt_int(tokens_in)
        add_cached = _clean_opt_int(tokens_cached)
        if add_in is not None and add_cached is not None and add_cached > add_in:
            add_cached = add_in
        add_out = _clean_opt_int(tokens_out)
        skip_scan = False
        if detail is None and add_in is None and add_cached is None and add_out is None:
            async with self._db._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self._db._configure_conn(conn)
                async with conn.execute(
                    "SELECT agent_id, model_id FROM session_outcomes WHERE run_id = ?", (run_id,)
                ) as cur:
                    hint = await cur.fetchone()
            if (
                hint is not None
                and str(hint["agent_id"]) == agent_id
                and str(hint["model_id"] or "") not in _DEFAULT_MODEL_IDS
            ):
                skip_scan = True
        if skip_scan:
            clean_model = ""
            clean_detail = None
        else:
            values = await load_project_values(canonical_project, *extra_folders)
            clean_model = scrub_with_values(values, raw_model) or ""
            clean_detail = scrub_with_values(values, detail)
        finished = ended_at or utc_now()
        started = started_at or finished
        duration = _duration_seconds(started_at, finished)

        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT * FROM session_outcomes WHERE run_id = ?", (run_id,)
                    ) as cur:
                        existing = await cur.fetchone()
                    if existing is None:
                        usd = estimate_cost_usd(agent_id, raw_model, add_in, add_cached, add_out)
                        await conn.execute(
                            """
                            INSERT INTO session_outcomes (
                                id, session_id, run_id, project_path, agent_id, model_id,
                                outcome, detail, tokens_in, tokens_cached, tokens_out,
                                estimated_usd, duration_seconds, landed, reverted, created_at, ended_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                            """,
                            (
                                uuid.uuid4().hex,
                                session_id,
                                run_id,
                                canonical_project,
                                agent_id,
                                clean_model,
                                outcome,
                                clean_detail,
                                add_in,
                                add_cached,
                                add_out,
                                usd,
                                duration,
                                started,
                                finished,
                            ),
                        )
                    else:
                        new_in = _add_opt(existing["tokens_in"], add_in)
                        new_cached = _add_opt(existing["tokens_cached"], add_cached)
                        new_out = _add_opt(existing["tokens_out"], add_out)
                        if new_in is not None and new_cached is not None and new_cached > new_in:
                            new_cached = new_in
                        existing_model = str(existing["model_id"] or "")
                        if (
                            add_in is None
                            and add_cached is None
                            and add_out is None
                            and str(existing["agent_id"]) == agent_id
                            and existing_model
                            and existing_model not in _DEFAULT_MODEL_IDS
                        ):
                            effective_model = existing_model
                            usd = existing["estimated_usd"]
                        else:
                            effective_model = _choose_model_id(existing_model, clean_model)
                            rate_model = (
                                raw_model
                                if raw_model and raw_model not in _DEFAULT_MODEL_IDS
                                else effective_model
                            )
                            usd = estimate_cost_usd(agent_id, rate_model, new_in, new_cached, new_out)
                        created = started_at or str(existing["created_at"])
                        next_duration = duration if duration is not None else existing["duration_seconds"]
                        await conn.execute(
                            """
                            UPDATE session_outcomes
                            SET project_path = ?, agent_id = ?, model_id = ?, outcome = ?,
                                detail = ?, tokens_in = ?, tokens_cached = ?, tokens_out = ?,
                                estimated_usd = ?, duration_seconds = ?, created_at = ?, ended_at = ?
                            WHERE run_id = ?
                            """,
                            (
                                canonical_project,
                                agent_id,
                                effective_model,
                                outcome,
                                clean_detail,
                                new_in,
                                new_cached,
                                new_out,
                                usd,
                                next_duration,
                                created,
                                finished,
                                run_id,
                            ),
                        )
                    if five_hour_share is not None or weekly_share is not None:
                        await conn.execute(
                            "UPDATE session_outcomes SET five_hour_share = COALESCE(?, five_hour_share), "
                            "weekly_share = COALESCE(?, weekly_share) WHERE run_id = ?",
                            (five_hour_share, weekly_share, run_id),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._db._run_write(_op)

    async def record_landed(self, session_id: str) -> int:
        """Mark unlanded runs for `session_id` as having reached the target branch."""
        await self._ensure_table()

        async def _op() -> int:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                cur = await conn.execute(
                    """
                    UPDATE session_outcomes SET landed = 1
                    WHERE session_id = ? AND outcome != 'reverted' AND landed = 0
                    """,
                    (session_id,),
                )
                await conn.commit()
                return cur.rowcount or 0

        return await self._db._run_write(_op)

    async def undo_last_revert(self, session_id: str) -> bool:
        """Delete the most recent revert row for `session_id` after undoing a restore."""
        await self._ensure_table()

        async def _op() -> bool:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                cur = await conn.execute(
                    """
                    DELETE FROM session_outcomes
                    WHERE id = (
                        SELECT id FROM session_outcomes
                        WHERE session_id = ? AND outcome = 'reverted'
                        ORDER BY created_at DESC, rowid DESC
                        LIMIT 1
                    )
                    """,
                    (session_id,),
                )
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self._db._run_write(_op)

    async def record_revert(
        self,
        *,
        session_id: str,
        project_path: str,
        agent_id: str,
        model_id: str | None = "",
        detail: str | None = None,
        extra_folders: Sequence[str] = (),
    ) -> str:
        """Record a user revert triggered by `go_back`."""
        await self._ensure_table()
        canonical_project = _canonical_project(project_path)
        values = await load_project_values(canonical_project, *extra_folders)
        clean_model = scrub_with_values(values, (model_id or "").strip()) or ""
        clean_detail = scrub_with_values(values, detail)
        row_id = uuid.uuid4().hex
        now = utc_now()

        async def _op() -> None:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                await conn.execute(
                    """
                    INSERT INTO session_outcomes (
                        id, session_id, run_id, project_path, agent_id, model_id,
                        outcome, detail, tokens_in, tokens_cached, tokens_out,
                        estimated_usd, duration_seconds, landed, reverted, created_at, ended_at
                    ) VALUES (?, ?, NULL, ?, ?, ?, 'reverted', ?, NULL, NULL, NULL, NULL, NULL, 0, 1, ?, ?)
                    """,
                    (
                        row_id,
                        session_id,
                        canonical_project,
                        agent_id,
                        clean_model,
                        clean_detail,
                        now,
                        now,
                    ),
                )
                await conn.commit()

        await self._db._run_write(_op)
        return row_id

    async def record_for(
        self,
        agent_id: str,
        *,
        project_path: str | set[str] | None = None,
        days: int | None = None,
    ) -> AgentRecord:
        """Aggregate landed, median duration, median rounds, and revert stats for one agent."""
        await self._ensure_table()
        where, params = _where_clause(agent_id=agent_id, project_path=project_path, days=days)
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute(
                f"SELECT session_id, outcome, duration_seconds, landed, reverted, five_hour_share, weekly_share FROM session_outcomes {where}",
                params,
            ) as cur:
                rows = await cur.fetchall()

        runs_by_session: dict[str, list[aiosqlite.Row]] = {}
        undone_sessions: set[str] = set()
        for row in rows:
            sid = str(row["session_id"])
            if row["reverted"]:
                undone_sessions.add(sid)
            if row["outcome"] != "reverted":
                runs_by_session.setdefault(sid, []).append(row)

        landed_ids = [
            sid
            for sid, session_rows in runs_by_session.items()
            if any(row["landed"] for row in session_rows)
        ]
        minutes_list: list[float] = []
        rounds_list: list[int] = []
        for sid in landed_ids:
            session_rows = runs_by_session[sid]
            rounds_list.append(len(session_rows))
            durations = [
                float(row["duration_seconds"])
                for row in session_rows
                if row["duration_seconds"] is not None
            ]
            if durations:
                minutes_list.append(sum(durations) / 60.0)

        def median_share(column: str) -> float | None:
            totals = [
                sum(row[column] for row in group)
                for group in runs_by_session.values()
                if all(row[column] is not None for row in group)
            ]
            return statistics.median(totals) if totals else None

        return AgentRecord(
            median_five_hour_share=median_share("five_hour_share"),
            median_weekly_share=median_share("weekly_share"),
            sessions=len(runs_by_session),
            landed=len(landed_ids),
            median_minutes=int(round(statistics.median(minutes_list))) if minutes_list else None,
            median_rounds=int(round(statistics.median(rounds_list))) if rounds_list else None,
            undone=len(undone_sessions),
        )

    async def cost_for(
        self,
        agent_id: str,
        *,
        project_path: str | set[str] | None = None,
        days: int | None = 7,
    ) -> AgentCost:
        """Aggregate token counts and API-equivalent cost estimate for one agent."""
        await self._ensure_table()
        where, params = _where_clause(
            agent_id=agent_id, project_path=project_path, days=days, runs_only=True
        )
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute(
                f"""
                SELECT model_id, tokens_in, tokens_cached, tokens_out, estimated_usd, created_at
                FROM session_outcomes {where}
                ORDER BY created_at ASC
                """,
                params,
            ) as cur:
                rows = await cur.fetchall()

        total_in = 0
        total_cached = 0
        total_out = 0
        usd_total = 0.0
        any_usd = False
        models: dict[str, dict[str, ModelCost]] = {}
        by_day: dict[str, dict[str, Any]] = {}

        for row in rows:
            t_in = row["tokens_in"]
            t_cached = row["tokens_cached"]
            t_out = row["tokens_out"]
            usd = row["estimated_usd"]
            if t_in is None and t_cached is None and t_out is None:
                continue
            day = str(row["created_at"])[:10]
            name = str(row["model_id"] or "")
            by_model = models.setdefault(day, {})
            if name not in by_model:
                by_model[name] = ModelCost(model_id=name, estimated_usd=0.0 if agent_id == "local" else None)
            model = by_model[name]
            model.tokens_in += int(t_in or 0)
            model.tokens_cached += int(t_cached or 0)
            model.tokens_out += int(t_out or 0)
            if usd is not None and agent_id != "local":
                model.estimated_usd = (model.estimated_usd or 0.0) + float(usd)
            bucket = by_day.setdefault(day, {"tokens_in": 0, "usd": 0.0, "any_usd": False})
            if t_in is not None:
                total_in += int(t_in)
                bucket["tokens_in"] += int(t_in)
            if t_cached is not None:
                total_cached += int(t_cached)
            if t_out is not None:
                total_out += int(t_out)
            if usd is not None:
                usd_total += float(usd)
                any_usd = True
                bucket["usd"] += float(usd)
                bucket["any_usd"] = True

        is_local = agent_id == "local"
        for entries in models.values():
            for model in entries.values():
                if model.estimated_usd is not None:
                    model.estimated_usd = round(model.estimated_usd, 4)
        daily = [
            DailyCost(
                day=day,
                tokens_cached=sum(m.tokens_cached for m in models[day].values()),
                tokens_out=sum(m.tokens_out for m in models[day].values()),
                by_model=[models[day][key] for key in sorted(models[day])],
                tokens_in=bucket["tokens_in"],
                estimated_usd=0.0 if is_local else (round(bucket["usd"], 4) if bucket["any_usd"] else None),
            )
            for day, bucket in sorted(by_day.items())
        ]
        estimated = 0.0 if is_local else (round(usd_total, 4) if any_usd else None)
        return AgentCost(
            tokens_in=total_in,
            tokens_cached=total_cached,
            tokens_out=total_out,
            estimated_usd=estimated,
            is_estimate=True,
            by_day=daily,
        )

    async def session_cost(self, session_id: str) -> dict[str, Any]:
        """Return token totals, estimated USD, and elapsed seconds for one session."""
        await self._ensure_table()
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute(
                """
                SELECT agent_id, tokens_in, tokens_cached, tokens_out, estimated_usd, duration_seconds, five_hour_share
                FROM session_outcomes
                WHERE session_id = ? AND outcome != 'reverted'
                """,
                (session_id,),
            ) as cur:
                rows = await cur.fetchall()

        total_in = 0
        total_cached = 0
        total_out = 0
        usd_total = 0.0
        any_usd = False
        seconds = 0.0
        any_seconds = False
        all_local = bool(rows) and all(row["agent_id"] == "local" for row in rows)
        for row in rows:
            if row["tokens_in"] is not None:
                total_in += int(row["tokens_in"])
            if row["tokens_cached"] is not None:
                total_cached += int(row["tokens_cached"])
            if row["tokens_out"] is not None:
                total_out += int(row["tokens_out"])
            if row["agent_id"] != "local" and row["estimated_usd"] is not None:
                usd_total += float(row["estimated_usd"])
                any_usd = True
            if row["duration_seconds"] is not None:
                seconds += float(row["duration_seconds"])
                any_seconds = True

        return {
            "tokens_in": total_in,
            "tokens_cached": total_cached,
            "tokens_out": total_out,
            "estimated_usd": 0.0 if all_local else (round(usd_total, 4) if any_usd else None),
            "seconds": round(seconds, 3) if any_seconds else None,
            "limit_share": (
                sum(row["five_hour_share"] for row in rows)
                if rows and all(row["five_hour_share"] is not None for row in rows) else None
            ),
        }

    async def list_runs(
        self,
        *,
        agent_id: str | None = None,
        project_path: str | set[str] | None = None,
        days: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> OutcomeRuns:
        """List session summaries behind record and cost numbers, flagging deleted sessions."""
        await self._ensure_table()
        page_limit = max(1, min(200, int(limit)))
        page_offset = max(0, int(offset))
        where, params = _where_clause(agent_id=agent_id, project_path=project_path, days=days)
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute(
                f"""
                SELECT * FROM session_outcomes {where}
                ORDER BY created_at ASC, rowid ASC
                """,
                params,
            ) as cur:
                rows = await cur.fetchall()

        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            sid = str(row["session_id"])
            entry = grouped.get(sid)
            if entry is None:
                entry = {
                    "session_id": sid,
                    "agent_id": str(row["agent_id"]),
                    "model_id": str(row["model_id"] or ""),
                    "project_path": str(row["project_path"]),
                    "rounds": 0,
                    "landed": False,
                    "undone": False,
                    "tokens_in": 0,
                    "tokens_cached": 0,
                    "tokens_out": 0,
                    "usd": 0.0,
                    "any_usd": False,
                    "all_local": True,
                    "seconds": 0.0,
                    "any_seconds": False,
                    "last_at": str(row["ended_at"] or row["created_at"]),
                }
                grouped[sid] = entry
            entry["last_at"] = max(entry["last_at"], str(row["ended_at"] or row["created_at"]))
            entry["outcome"] = row["outcome"]
            if row["reverted"]:
                entry["undone"] = True
            if row["outcome"] == "reverted":
                continue
            incoming_agent = str(row["agent_id"])
            incoming_model = str(row["model_id"] or "")
            if entry["rounds"] == 0 or entry["agent_id"] != incoming_agent:
                entry["model_id"] = incoming_model
            else:
                entry["model_id"] = _choose_model_id(entry["model_id"], incoming_model)
            entry["agent_id"] = incoming_agent
            entry["project_path"] = str(row["project_path"])
            entry["rounds"] += 1
            if row["landed"]:
                entry["landed"] = True
            if row["agent_id"] != "local":
                entry["all_local"] = False
            if row["tokens_in"] is not None:
                entry["tokens_in"] += int(row["tokens_in"])
            if row["tokens_cached"] is not None:
                entry["tokens_cached"] += int(row["tokens_cached"])
            if row["tokens_out"] is not None:
                entry["tokens_out"] += int(row["tokens_out"])
            if row["agent_id"] != "local" and row["estimated_usd"] is not None:
                entry["usd"] += float(row["estimated_usd"])
                entry["any_usd"] = True
            if row["duration_seconds"] is not None:
                entry["seconds"] += float(row["duration_seconds"])
                entry["any_seconds"] = True

        ordered = sorted(grouped.values(), key=lambda item: (item["last_at"], item["session_id"]), reverse=True)
        total = len(ordered)
        page = ordered[page_offset : page_offset + page_limit]
        titles: dict[str, str] = {}
        if page:
            ids = [item["session_id"] for item in page]
            marks = ", ".join("?" for _ in ids)
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                async with conn.execute(
                    f"SELECT id, title FROM sessions WHERE deleted_at IS NULL AND id IN ({marks})",
                    ids,
                ) as cur:
                    titles = {str(r[0]): str(r[1]) for r in await cur.fetchall()}

        runs = [
            OutcomeRunRow(
                session_id=item["session_id"],
                title=titles.get(item["session_id"], words.DELETED_SESSION),
                deleted=item["session_id"] not in titles,
                agent_id=item["agent_id"],
                model_id=item["model_id"],
                project_path=item["project_path"],
                rounds=item["rounds"],
                landed=item["landed"],
                undone=item["undone"],
                tokens_in=item["tokens_in"],
                tokens_cached=item["tokens_cached"],
                tokens_out=item["tokens_out"],
                estimated_usd=(
                    0.0
                    if item["rounds"] > 0 and item["all_local"]
                    else (round(item["usd"], 4) if item["any_usd"] else None)
                ),
                duration_seconds=round(item["seconds"], 3) if item["any_seconds"] else None,
                last_at=item["last_at"],
                outcome=item["outcome"],
            )
            for item in page
        ]
        return OutcomeRuns(runs=runs, total=total, limit=page_limit, offset=page_offset)


async def _record_ending_inner(
    turn: AgentTurn,
    ending: Ending,
    model_id: str | None,
) -> None:
    runner = getattr(turn, "_runner", None)
    outcomes: Outcomes | None = getattr(runner, "outcomes", None)
    if outcomes is None:
        return
    session = turn.session
    keeper = getattr(runner, "keeper", None)
    project_path = (
        keeper.project_of(session)
        if keeper is not None
        else os.path.realpath(session.copy_of or session.workspace_path)
    )
    extra = [session.workspace_path]
    if session.copy_of:
        extra.append(session.copy_of)
    try:
        async with asyncio.timeout(_RECORD_TIMEOUT_SECONDS):
            await outcomes.record_usage(
                session_id=session.id,
                run_id=turn._run_id,
                project_path=project_path,
                agent_id=session.agent_id,
                model_id=model_id or session.model_id,
                outcome=ending.outcome,
                detail=ending.detail,
                tokens_in=ending.tokens_in,
                tokens_cached=ending.tokens_cached,
                tokens_out=ending.tokens_out,
                extra_folders=extra,
            )
    except Exception as exc:
        logger.warning("Could not record agent usage: %s", type(exc).__name__)


async def record_ending(
    turn: AgentTurn,
    ending: Ending,
    *,
    model_id: str | None = None,
) -> None:
    """Pass usage counts from an agent driver's `Ending` into the outcome ledger."""
    runner = getattr(turn, "_runner", None)
    if getattr(runner, "outcomes", None) is None:
        return
    coro = _record_ending_inner(turn, ending, model_id)
    let_close = getattr(runner, "let_close", None)
    if let_close is not None:
        await let_close(coro)
    else:
        await asyncio.shield(asyncio.create_task(coro))
