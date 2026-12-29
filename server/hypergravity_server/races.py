"""Side-by-side races of two or three agents on the same task and base commit."""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiosqlite
from pydantic import BaseModel, Field, field_validator

from . import git_work, words
from .agents import LOCAL_AGENT
from .db import utc_now
from .files import text as texts
from .files.hiding import Values, without_secrets
from .files.net import get_global_values
from .files.where import LARGEST, bring_keys, files_with_keys
from .git_run import GitProblem, ask, run
from .hyg.words import count
from .models import (
    AgentID,
    AgentMode,
    ReasoningEffort,
    SandboxPolicy,
    SessionSummary,
    Work,
    WorkRace,
    title_for,
)

from .work import active_guard_findings

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

# A file that is only in the cloud. Reading it would load it.
_IS_ELSEWHERE = 0x40000000

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS races (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    prompt TEXT NOT NULL,
    base_commit TEXT NOT NULL,
    kept_session_id TEXT,
    recommended_session_id TEXT,
    why_recommended TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- No foreign key on sessions so metrics survive archival or manual session deletion.
CREATE TABLE IF NOT EXISTS race_entries (
    race_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    agent_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    copy_path TEXT NOT NULL,
    checks_passed INTEGER,
    checks_failed INTEGER,
    added INTEGER,
    removed INTEGER,
    files INTEGER,
    seconds REAL,
    estimated_usd REAL,
    limit_share REAL,
    copy_removed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (race_id, session_id),
    FOREIGN KEY (race_id) REFERENCES races(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_race_entries_session
    ON race_entries(session_id);
"""


class RaceNotFound(RuntimeError):
    """No race exists with this ID."""


class RaceConflict(RuntimeError):
    """The race operation cannot proceed in the current state."""


class RaceAgent(BaseModel):
    agent_id: AgentID
    model_id: str = Field(default="default", min_length=1, max_length=200)


class CreateRaceRequest(BaseModel):
    project: str = Field(min_length=1, max_length=4096)
    prompt: str = Field(min_length=1, max_length=100_000)
    agents: list[RaceAgent] = Field(min_length=2, max_length=3)
    agent_mode: AgentMode = "agent"
    sandbox_policy: SandboxPolicy = "workspace"
    reasoning_effort: ReasoningEffort = "medium"

    @field_validator("prompt")
    @classmethod
    def _non_blank_prompt(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a prompt.")
        return value


class KeepRaceRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=100)


class RemoveLoserRequest(BaseModel):
    confirm: bool
    session_id: str | None = Field(default=None, max_length=100)


class RaceEntry(BaseModel):
    session_id: str
    agent_id: str
    model_id: str
    checks_passed: int | None = None
    checks_failed: int | None = None
    added: int | None = None
    removed: int | None = None
    files: int | None = None
    seconds: float | None = None
    # Populated once l5-3 (outcomes.py) lands.
    estimated_usd: float | None = None
    # Populated once l5-1 (5-hour pacing) lands.
    limit_share: float | None = None
    copy_removed: bool = False


class RaceComparison(BaseModel):
    id: str
    project: str
    base_commit: str
    kept_session_id: str | None = None
    recommended_session_id: str | None = None
    why_recommended: str | None = None
    loser_removed: bool = False
    entries: list[RaceEntry] = Field(default_factory=list)


@dataclass
class _EntryRow:
    race_id: str
    session_id: str
    position: int
    agent_id: str
    model_id: str
    copy_path: str
    checks_passed: int | None = None
    checks_failed: int | None = None
    added: int | None = None
    removed: int | None = None
    files: int | None = None
    seconds: float | None = None
    estimated_usd: float | None = None
    limit_share: float | None = None
    copy_removed: bool = False

    def metrics(self) -> tuple[Any, ...]:
        return (
            self.checks_passed,
            self.checks_failed,
            self.added,
            self.removed,
            self.files,
            self.seconds,
            self.estimated_usd,
            self.limit_share,
            int(self.copy_removed),
        )

    def to_model(self) -> RaceEntry:
        return RaceEntry(
            session_id=self.session_id,
            agent_id=self.agent_id,
            model_id=self.model_id,
            checks_passed=self.checks_passed,
            checks_failed=self.checks_failed,
            added=self.added,
            removed=self.removed,
            files=self.files,
            seconds=self.seconds,
            estimated_usd=self.estimated_usd,
            limit_share=self.limit_share,
            copy_removed=self.copy_removed,
        )


@dataclass
class _RaceRow:
    id: str
    project: str
    prompt: str
    base_commit: str
    kept_session_id: str | None
    recommended_session_id: str | None
    why_recommended: str | None
    created_at: str
    updated_at: str
    entries: list[_EntryRow]

    def to_model(self) -> RaceComparison:
        losers = [e for e in self.entries if e.session_id != self.kept_session_id] if self.kept_session_id else []
        return RaceComparison(
            id=self.id,
            project=self.project,
            base_commit=self.base_commit,
            kept_session_id=self.kept_session_id,
            recommended_session_id=self.recommended_session_id,
            why_recommended=self.why_recommended,
            loser_removed=bool(losers) and all(e.copy_removed for e in losers),
            entries=[e.to_model() for e in self.entries],
        )


async def _project_values(project: str) -> Values:
    """Loads secret values directly from the project's env/key files."""
    values = Values()
    root = await ask(project, "rev-parse", "--show-toplevel") or project
    kept = await files_with_keys(root)
    for rel in kept.paths:
        target = Path(root) / rel

        def _read(path: Path = target) -> bytes | None:
            # Follow symlinks so linked .env files are read and checked against their target.
            st = os.stat(path)
            if not stat.S_ISREG(st.st_mode) or st.st_size > LARGEST:
                return None
            if getattr(st, "st_flags", 0) & _IS_ELSEWHERE:
                return None
            with open(path, "rb") as file:
                opened = os.fstat(file.fileno())
                if not stat.S_ISREG(opened.st_mode) or opened.st_size > LARGEST:
                    return None
                if getattr(opened, "st_flags", 0) & _IS_ELSEWHERE:
                    return None
                return file.read(LARGEST)

        try:
            data = await asyncio.to_thread(_read)
            if data is None:
                continue
            text, _ = texts.read(data)
        except (OSError, texts.NotText):
            continue
        values.learn(rel, text)
    return values


def _scrub(text: str, values: Values) -> str:
    shared = get_global_values()
    if shared is None:
        return values.out_of(text)
    shared_entries = (
        shared.snapshot_with_version()[1]
        if hasattr(shared, "snapshot_with_version")
        else dict(shared._names)
    )
    if not shared_entries:
        return values.out_of(text)
    if not values._names:
        return shared.out_of(text)
    combined = Values()
    combined._names = dict(values._names)
    for piece, name in shared_entries.items():
        combined._names.setdefault(piece, name)
    combined._longest_first = sorted(combined._names, key=len, reverse=True)
    return combined.out_of(text)


def _parse_utc(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None


def _elapsed_seconds(session: SessionSummary) -> float | None:
    if session.last_run is None or not session.last_run.started_at or not session.last_run.ended_at:
        return None
    start = _parse_utc(session.last_run.started_at)
    end = _parse_utc(session.last_run.ended_at)
    if start is None or end is None:
        return None
    return round(max(0.0, (end - start).total_seconds()), 1)


_MAX_UNTRACKED_BYTES = 2 * 1024 * 1024
_BAD_OUTCOMES = {"error", "stopped"}


def _count_untracked_lines(path: Path) -> int:
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_UNTRACKED_BYTES:
        return 0
    if getattr(st, "st_flags", 0) & _IS_ELSEWHERE:
        return 0
    data = path.read_bytes()
    if not data or b"\0" in data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


async def _git_diff_stats(copy_path: str, base_commit: str) -> tuple[int, int, int] | None:
    if not base_commit or base_commit.startswith("-"):
        return None
    code, out, _ = await run(["git", "diff", "--numstat", base_commit], copy_path, limit=15)
    if code != 0:
        return None
    added = removed = files = 0
    for line in out.splitlines():
        parts = line.split("\t", 2)
        if len(parts) < 3:
            continue
        files += 1
        if parts[0].isdigit():
            added += int(parts[0])
        if parts[1].isdigit():
            removed += int(parts[1])
    ls_code, ls_out, _ = await run(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"], copy_path, limit=15
    )
    if ls_code == 0 and ls_out:
        untracked = [rel for rel in ls_out.split("\0") if rel]
        files += len(untracked)
        base = Path(copy_path)

        def _sum_lines() -> int:
            total = 0
            for rel in untracked:
                with suppress(OSError):
                    total += _count_untracked_lines(base / rel)
            return total

        added += await asyncio.to_thread(_sum_lines)
    return (added, removed, files)


def _line_total(entry: _EntryRow) -> int | None:
    if entry.added is None or entry.removed is None:
        return None
    return entry.added + entry.removed


def _score_key(entry: _EntryRow, outcome: str | None) -> tuple[int, int, int, int, int, float]:
    bad = 1 if outcome in _BAD_OUTCOMES else 0
    has_checks = entry.checks_passed is not None or entry.checks_failed is not None
    failed = entry.checks_failed or 0
    passed = entry.checks_passed or 0
    if has_checks and failed == 0 and passed > 0:
        tier = 0
    elif has_checks and failed == 0:
        tier = 1
    elif has_checks:
        tier = 2
    else:
        tier = 3
    lines = _line_total(entry)
    secs = entry.seconds if entry.seconds is not None else float("inf")
    return (bad, tier, failed, -passed, lines if lines is not None else 10**9, secs)


def _rank_entry(entry: _EntryRow, outcome: str | None = None) -> tuple[int, int, int, int, int, float, int]:
    return (*_score_key(entry, outcome), entry.position)


def _recommend(
    entries: list[_EntryRow], *, outcomes: dict[str, str | None] | None = None
) -> tuple[str | None, str | None]:
    eligible = [
        e for e in entries if e.checks_passed is not None or e.checks_failed is not None or e.files is not None
    ]
    if not eligible:
        return None, None
    outcome_of = outcomes or {}
    ranked = sorted(eligible, key=lambda e: _rank_entry(e, outcome_of.get(e.session_id)))
    winner = ranked[0]
    w_outcome = outcome_of.get(winner.session_id)
    if w_outcome in _BAD_OUTCOMES:
        return None, None
    runner_up = ranked[1] if len(ranked) > 1 else None
    w_key = _score_key(winner, w_outcome)
    if runner_up is not None and w_key == _score_key(runner_up, outcome_of.get(runner_up.session_id)):
        return None, None
    w_lines = _line_total(winner)
    r_lines = _line_total(runner_up) if runner_up is not None else None
    w_pass = winner.checks_passed or 0
    w_fail = winner.checks_failed or 0
    has_checks = winner.checks_passed is not None or winner.checks_failed is not None
    r_has_checks = (
        runner_up is not None and (runner_up.checks_passed is not None or runner_up.checks_failed is not None)
    )
    r_bad = runner_up is not None and outcome_of.get(runner_up.session_id) in _BAD_OUTCOMES

    if has_checks and w_fail == 0 and w_pass > 0:
        if r_bad:
            why = f"Finished and passed {count(w_pass, 'check')}."  # words: draft
        elif runner_up is not None and (runner_up.checks_failed or 0) > 0:
            why = f"Passed {count(w_pass, 'check')} while the other failed {runner_up.checks_failed}."  # words: draft
        elif runner_up is not None and (runner_up.checks_passed or 0) > 0 and (runner_up.checks_failed or 0) == 0:
            if w_lines is not None and r_lines is not None and w_lines < r_lines and w_pass == (runner_up.checks_passed or 0):
                label = "1 check" if w_pass == 1 else f"all {w_pass} checks"
                why = f"Passed {label} with fewer changed lines."  # words: draft
            elif w_pass > (runner_up.checks_passed or 0):
                why = f"Passed {count(w_pass, 'check')} with no failures."  # words: draft
            elif winner.seconds is not None and runner_up.seconds is not None and winner.seconds < runner_up.seconds:
                why = f"Passed {count(w_pass, 'check')} in less time."  # words: draft
            else:
                why = f"Passed {count(w_pass, 'check')} with no failures."  # words: draft
        else:
            why = f"Passed {count(w_pass, 'check')} with no failures."  # words: draft
        return winner.session_id, why
    if has_checks and w_fail > 0 and runner_up is not None and not r_has_checks:
        return winner.session_id, f"Ran checks ({w_fail} failed) while the other didn’t."  # words: draft
    if (
        runner_up is not None
        and winner.checks_failed is not None
        and runner_up.checks_failed is not None
        and w_fail < runner_up.checks_failed
    ):
        return winner.session_id, f"Fewer failed checks ({w_fail})."  # words: draft
    if runner_up is not None and r_bad:
        return winner.session_id, "Finished while the other didn’t."  # words: draft
    if runner_up is not None and w_lines is not None and r_lines is not None and w_lines < r_lines:
        return winner.session_id, f"Fewer changed lines ({w_lines} vs. {r_lines})."  # words: draft
    if (
        runner_up is not None
        and winner.seconds is not None
        and runner_up.seconds is not None
        and winner.seconds < runner_up.seconds
    ):
        return winner.session_id, "Finished in less time."  # words: draft
    return None, None


def _event_payload(race: RaceComparison) -> dict[str, Any]:
    return {
        "id": race.id,
        "project": race.project,
        "kept_session_id": race.kept_session_id,
        "recommended_session_id": race.recommended_session_id,
        "loser_removed": race.loser_removed,
    }


def _row_to_entry(row: aiosqlite.Row) -> _EntryRow:
    return _EntryRow(
        race_id=str(row["race_id"]),
        session_id=str(row["session_id"]),
        position=int(row["position"]),
        agent_id=str(row["agent_id"]),
        model_id=str(row["model_id"]),
        copy_path=str(row["copy_path"]),
        checks_passed=row["checks_passed"],
        checks_failed=row["checks_failed"],
        added=row["added"],
        removed=row["removed"],
        files=row["files"],
        seconds=float(row["seconds"]) if row["seconds"] is not None else None,
        estimated_usd=float(row["estimated_usd"]) if row["estimated_usd"] is not None else None,
        limit_share=float(row["limit_share"]) if row["limit_share"] is not None else None,
        copy_removed=bool(row["copy_removed"]),
    )


class Races:
    """Manages race creation, comparison metrics, winner selection, and loser removal."""

    def __init__(
        self,
        agent: AgentRunner,
        keeper: WorkKeeper,
        default_model_of: Callable[[str], Awaitable[str]],
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        session_lock: Callable[[str], asyncio.Lock] | None = None,
        on_work_changed: Callable[[str], None] | None = None,
    ) -> None:
        self._agent = agent
        self._db = agent.db
        self._keeper = keeper
        self._default_model_of = default_model_of
        self._on_event = on_event
        self._session_lock = session_lock
        self._on_work_changed = on_work_changed
        self._schema_ready = False
        self._schema_lock = asyncio.Lock()
        self._locks: dict[str, asyncio.Lock] = {}
        self._races: dict[str, RaceComparison] = {}
        self._session_to_race: dict[str, str] = {}
        self._refreshing: set[str] = set()
        self._refresh_again: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()

    def _lock(self, race_id: str) -> asyncio.Lock:
        return self._locks.setdefault(race_id, asyncio.Lock())

    async def _ensure_schema(self) -> None:
        if self._schema_ready:
            return
        async with self._schema_lock:
            if self._schema_ready:
                return

            async def _op() -> None:
                async with self._db._connect() as conn:
                    await conn.executescript(SCHEMA_SQL)
                    await self._db._configure_conn(conn)
                    await conn.commit()

            await self._db._run_write(_op)
            self._schema_ready = True

    async def start(self) -> None:
        await self._ensure_schema()
        for race in await self._load_all():
            self._cache(race.to_model())

    async def close(self) -> None:
        tasks = list(self._tasks)
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def is_racing(self, session_id: str) -> bool:
        race = self._races.get(self._session_to_race.get(session_id, ""))
        return race is not None and race.kept_session_id is None

    def attach_work_to(self, session_id: str, work: Work) -> Work:
        """Attaches `work.race` to a `Work` object from cached state without I/O."""
        race_id = self._session_to_race.get(session_id)
        if race_id is None:
            return work
        race = self._races.get(race_id)
        if race is None:
            return work
        badge = WorkRace(
            id=race.id,
            recommended=race.recommended_session_id == session_id,
            kept=race.kept_session_id == session_id,
        )
        return work.model_copy(update={"race": badge})

    def attach_work(self, session: SessionSummary) -> SessionSummary:
        """Attaches `work.race` from cached state without hitting SQLite or probing agents."""
        if session.work is None:
            return session
        return session.model_copy(update={"work": self.attach_work_to(session.id, session.work)})

    def hear_work(self, session_id: str) -> None:
        """Schedules a refresh when `WorkKeeper.tell()` runs for an undecided race session."""
        race_id = self._session_to_race.get(session_id)
        if race_id is None:
            return
        race = self._races.get(race_id)
        if race is not None and race.kept_session_id is not None:
            return
        if self._agent.is_running(session_id) or self._keeper.is_paused(session_id):
            return
        self._refresh_later(race_id)

    def hear(self, session_id: str, event: dict[str, Any]) -> None:
        """Schedules a metric refresh when a race session finishes or updates its work."""
        race_id = self._session_to_race.get(session_id)
        if race_id is None:
            return
        kind = event.get("type")
        if kind == "work_updated" or (kind == "status" and event.get("state") == "idle"):
            self._refresh_later(race_id)

    def _refresh_later(self, race_id: str) -> None:
        if race_id in self._refreshing:
            self._refresh_again.add(race_id)
            return
        self._refreshing.add(race_id)

        async def _run() -> None:
            try:
                while True:
                    self._refresh_again.discard(race_id)
                    await self.get(race_id, emit_if_changed=True)
                    if race_id not in self._refresh_again:
                        break
            except RaceNotFound:
                return
            except Exception:
                logger.exception("Could not refresh race %s", race_id)
            finally:
                self._refreshing.discard(race_id)
                self._refresh_again.discard(race_id)

        task = asyncio.create_task(_run(), name=f"hg-race-refresh-{race_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _cache(self, race: RaceComparison) -> None:
        self._races[race.id] = race
        for entry in race.entries:
            self._session_to_race[entry.session_id] = race.id

    async def _emit(self, race: RaceComparison) -> None:
        if self._on_event is not None:
            await self._on_event(_event_payload(race))

    def _notify_work(self, race: RaceComparison) -> None:
        if self._on_work_changed is None:
            return
        for entry in race.entries:
            self._on_work_changed(entry.session_id)

    async def _validate_agents(self, agents: list[RaceAgent]) -> None:
        infos = {info.id: info for info in self._agent.agents.infos()}
        needs_settle = False
        for spec in agents:
            if spec.agent_id == LOCAL_AGENT:
                continue
            if spec.agent_id not in infos:
                if not await self._agent.agents.knows(spec.agent_id):
                    raise RaceConflict(words.AGENT_NOT_AVAILABLE)
                infos = {info.id: info for info in self._agent.agents.infos()}
            info = infos.get(spec.agent_id)
            if info is not None and info.state == "checking":
                needs_settle = True
        if needs_settle:
            infos = {info.id: info for info in await self._agent.agents.settled()}
        for spec in agents:
            if spec.agent_id == LOCAL_AGENT:
                if not await self._agent.lmstudio.is_online():
                    raise RaceConflict("The model runner on this computer isn’t running.")  # words: draft
                continue
            info = infos.get(spec.agent_id)
            if info is None:
                raise RaceConflict(words.AGENT_NOT_AVAILABLE)
            if info.state != "ready":
                raise RaceConflict(info.detail or f"{info.name} isn’t ready to race.")  # words: draft

    async def create(self, body: CreateRaceRequest, *, project: str | None = None) -> RaceComparison:
        await self._ensure_schema()
        folder = project or body.project
        root = await ask(folder, "rev-parse", "--show-toplevel")
        if root is None:
            raise RaceConflict(words.RACE_NEEDS_GIT)
        canonical = await git_work.project_of(root)
        base_commit = await git_work.tip_of(canonical, "HEAD")
        if base_commit is None:
            raise RaceConflict("Creating a copy requires at least 1 commit.")
        await self._validate_agents(body.agents)

        values = await _project_values(canonical)
        scrubbed_prompt = _scrub(body.prompt, values)
        title = title_for(without_secrets(scrubbed_prompt))
        race_id = f"race-{uuid.uuid4().hex[:8]}"
        now = utc_now()

        created_copies: list[tuple[str, str]] = []
        created_sessions: set[str] = set()
        used_prefixes: set[str] = set()
        entries: list[_EntryRow] = []
        inserted = False
        cached = False
        try:
            for position, spec in enumerate(body.agents):
                sid = str(uuid.uuid4())
                while sid.replace("-", "")[:6] in used_prefixes:
                    sid = str(uuid.uuid4())
                used_prefixes.add(sid.replace("-", "")[:6])
                copy_path = await git_work.make_copy(canonical, sid, base_commit=base_commit)
                created_copies.append((sid, copy_path))
                await bring_keys(canonical, copy_path)
                model_id = (
                    await self._default_model_of(LOCAL_AGENT)
                    if spec.agent_id == LOCAL_AGENT and spec.model_id == "default"
                    else spec.model_id
                )
                session = await self._db.create_session(
                    session_id=sid,
                    title=title,
                    workspace_path=copy_path,
                    copy_of=canonical,
                    agent_id=spec.agent_id,
                    model_id=model_id,
                    reasoning_effort=body.reasoning_effort,
                    agent_mode=body.agent_mode,
                    sandbox_policy=body.sandbox_policy,
                )
                created_sessions.add(sid)
                # Several would do the same thing in the same app.
                self._agent.without_apps(sid)
                await self._keeper.created(session)
                await self._agent.nets.begin(sid, copy_path, canonical)
                entries.append(
                    _EntryRow(
                        race_id=race_id,
                        session_id=sid,
                        position=position,
                        agent_id=spec.agent_id,
                        model_id=model_id,
                        copy_path=copy_path,
                    )
                )

            race_row = _RaceRow(
                id=race_id,
                project=canonical,
                prompt=scrubbed_prompt,
                base_commit=base_commit,
                kept_session_id=None,
                recommended_session_id=None,
                why_recommended=None,
                created_at=now,
                updated_at=now,
                entries=entries,
            )
            await self._insert_race(race_row)
            inserted = True
            model = race_row.to_model()
            self._cache(model)
            cached = True
            for entry in entries:
                await self._agent.handle_user_message(entry.session_id, scrubbed_prompt)
        except BaseException as exc:
            if cached:
                self._races.pop(race_id, None)
                for entry in entries:
                    if self._session_to_race.get(entry.session_id) == race_id:
                        self._session_to_race.pop(entry.session_id, None)
            if inserted:
                with suppress(Exception):
                    await self._delete_race(race_id)
            for sid, copy_path in reversed(created_copies):
                if sid in created_sessions:
                    with suppress(Exception):
                        await self._agent.stop(sid)
                    with suppress(Exception):
                        await self._db.delete_session(sid)
                    with suppress(Exception):
                        self._keeper.forget(sid)
                with suppress(Exception):
                    self._agent.nets.forget(sid)
                with suppress(GitProblem, OSError):
                    await git_work.remove_copy(copy_path, has_landed=True)
                with suppress(GitProblem, OSError):
                    await git_work.forget_snapshots(canonical, sid)
            if isinstance(exc, GitProblem):
                raise RaceConflict(str(exc)) from exc
            raise

        await self._emit(model)
        return model

    async def get(self, race_id: str, *, emit_if_changed: bool = False) -> RaceComparison:
        await self._ensure_schema()
        async with self._lock(race_id):
            race = await self._load_race(race_id)
            if race is None:
                raise RaceNotFound(words.NO_SUCH_RACE)
            changed = await self._refresh_race(race)
            model = race.to_model()
            self._cache(model)
        if emit_if_changed and changed:
            self._notify_work(model)
            await self._emit(model)
        return model

    async def keep(self, race_id: str, session_id: str) -> RaceComparison:
        await self._ensure_schema()
        async with self._lock(race_id):
            race = await self._load_race(race_id)
            if race is None:
                raise RaceNotFound(words.NO_SUCH_RACE)
            if race.kept_session_id is not None:
                raise RaceConflict(words.RACE_ALREADY_DECIDED)
            target = next((e for e in race.entries if e.session_id == session_id), None)
            if target is None:
                raise RaceConflict(words.SESSION_NOT_IN_RACE)
            await self._refresh_race(race, force_save=False)
            race.kept_session_id = session_id
            race.updated_at = utc_now()
            values = await _project_values(race.project)
            if race.why_recommended is not None:
                race.why_recommended = _scrub(race.why_recommended, values)
            await self._save_race(race)
            model = race.to_model()
            self._cache(model)
        self._notify_work(model)
        await self._emit(model)
        return model

    async def remove_loser(
        self, race_id: str, *, confirm: bool, session_id: str | None = None
    ) -> RaceComparison:
        await self._ensure_schema()
        changed = False
        failed: BaseException | None = None
        async with self._lock(race_id):
            race = await self._load_race(race_id)
            if race is None:
                raise RaceNotFound(words.NO_SUCH_RACE)
            if not confirm:
                raise RaceConflict(words.RACE_CONFIRM_REMOVE)
            if race.kept_session_id is None:
                raise RaceConflict(words.RACE_NO_WINNER)
            if session_id is not None:
                entry = next((e for e in race.entries if e.session_id == session_id), None)
                if entry is None or entry.session_id == race.kept_session_id:
                    raise RaceConflict(words.SESSION_NOT_IN_RACE)
                losers = [entry]
            else:
                losers = [e for e in race.entries if e.session_id != race.kept_session_id]

            pending = [e for e in losers if not e.copy_removed]
            if not pending:
                model = race.to_model()
                self._cache(model)
                return model

            # Capture latest metrics before any copy removal or archival.
            await self._refresh_race(race)
            try:
                for entry in pending:
                    await self._remove_one_loser(race, entry)
                    changed = True
            except BaseException as exc:
                failed = exc
            finally:
                if changed:
                    race.updated_at = utc_now()
                    await self._save_race(race)
                    model = race.to_model()
                    self._cache(model)
            model = race.to_model()
            self._cache(model)
        if changed and not isinstance(failed, asyncio.CancelledError):
            await self._emit(model)
        if failed is not None:
            raise failed
        return model

    async def _ensure_removable(self, sid: str) -> None:
        if self._keeper.is_paused(sid) or await self._db.is_soft_deleted(sid):
            raise RaceConflict(words.NOT_OFFERED)
        is_active, _ = self._agent.get_runtime_status(sid)
        live = self._keeper.live(sid)
        if is_active or live.checking is not None or live.landing is not None:
            raise RaceConflict(words.STOP_BEFORE_ARCHIVE)
        existing = await self._db.get_session(sid)
        if existing is not None:
            work = self._keeper.work_for(self._agent.with_status(existing))
            if work.state == "working":
                raise RaceConflict(words.STOP_BEFORE_ARCHIVE)

    async def _remove_one_loser(self, race: _RaceRow, entry: _EntryRow) -> None:
        sid = entry.session_id
        async with AsyncExitStack() as stack:
            if self._session_lock is not None:
                await stack.enter_async_context(self._session_lock(sid))
            await self._ensure_removable(sid)
            copy_path = entry.copy_path
            in_trash = False
            if Path(copy_path).is_dir():
                if not git_work.is_our_copy(copy_path):
                    # words: draft
                    raise RaceConflict(f"Couldn’t remove the copy. It’s still at {copy_path}.")
                await self._agent.closed()
                await self._ensure_removable(sid)
                try:
                    removed = await git_work.remove_copy(copy_path, has_landed=True)
                except (GitProblem, OSError) as exc:
                    # words: draft
                    raise RaceConflict(str(exc) or f"Couldn’t remove the copy. It’s still at {copy_path}.") from exc
                if removed is None:
                    reason: str | None = None
                    with suppress(GitProblem, OSError):
                        found_reason = await git_work.why_keep_copy(copy_path)
                        # has_landed=True bypasses the unmerged-commits check, so that cannot be why removal failed.
                        if found_reason != "it has commits that aren’t anywhere else":
                            reason = found_reason
                    if reason:
                        # words: draft
                        raise RaceConflict(f"Couldn’t remove the copy because {reason}. It’s still at {copy_path}.")
                    # words: draft
                    raise RaceConflict(f"Couldn’t remove the copy. It’s still at {copy_path}.")
                in_trash = removed.only_there is not None

            with suppress(GitProblem, OSError):
                await git_work.forget_snapshots(race.project, sid)
            existing = await self._db.get_session(sid)
            if existing is not None:
                await self._db.update_session(
                    sid,
                    archived_at=existing.archived_at or utc_now(),
                    workspace_path=race.project,
                )
                if self._keeper.record_of(sid) is not None:
                    await self._keeper.has_no_copy(sid, race.project, in_trash=in_trash)
            entry.copy_removed = True

    async def _refresh_race(self, race: _RaceRow, *, force_save: bool = False) -> bool:
        if race.kept_session_id is not None:
            return False
        changed = False
        outcomes: dict[str, str | None] = {}
        for entry in race.entries:
            entry_changed, outcome = await self._refresh_entry(race, entry)
            outcomes[entry.session_id] = outcome
            if entry_changed:
                changed = True
        eligible = [entry for entry in race.entries
                    if not active_guard_findings(self._keeper.record_of(entry.session_id))]
        rec_id, why = _recommend(eligible, outcomes=outcomes)
        if why is not None:
            values = await _project_values(race.project)
            why = _scrub(why, values)
        if rec_id != race.recommended_session_id or why != race.why_recommended:
            race.recommended_session_id = rec_id
            race.why_recommended = why
            changed = True
        if changed or force_save:
            race.updated_at = utc_now()
            await self._save_race(race)
        return changed

    async def _refresh_entry(self, race: _RaceRow, entry: _EntryRow) -> tuple[bool, str | None]:
        if entry.copy_removed:
            return False, None
        before = entry.metrics()
        outcome: str | None = None
        session = await self._db.get_session(entry.session_id)
        if session is not None and not self._keeper.is_paused(entry.session_id):
            outcome = session.last_run.outcome if session.last_run is not None else None
            work = self._keeper.work_for(self._agent.with_status(session))
            facts = self._keeper.facts_of(entry.session_id)
            if work.checks is not None:
                if work.checks.state in ("passed", "failed"):
                    entry.checks_passed = work.checks.passed
                    entry.checks_failed = work.checks.failed
                else:
                    entry.checks_passed = None
                    entry.checks_failed = None
            elif facts is not None and facts.results:
                # Fall back to stored check results when the engine is unavailable.
                chosen_ids = {c.id for c in self._keeper._chosen.of(race.project).checks}
                if chosen_ids:
                    known = {r.check: r for r in facts.results if r.check in chosen_ids}
                    bad = [r for r in known.values() if r.state != "passed"]
                    if bad or len(known) == len(chosen_ids):
                        entry.checks_passed = sum(
                            r.passed if r.is_counted else int(r.state == "passed") for r in known.values()
                        )
                        entry.checks_failed = sum(max(r.failed, 1) for r in bad)
                    else:
                        entry.checks_passed = None
                        entry.checks_failed = None
                else:
                    entry.checks_passed = None
                    entry.checks_failed = None
            else:
                entry.checks_passed = None
                entry.checks_failed = None
            if active_guard_findings(self._keeper.record_of(entry.session_id)) and not entry.checks_failed:
                entry.checks_passed = entry.checks_failed = None
            if facts is not None and facts.is_repo and (facts.files or facts.added or facts.removed):
                entry.added = facts.added
                entry.removed = facts.removed
                entry.files = facts.files
            elif Path(entry.copy_path).is_dir():
                stats = await _git_diff_stats(entry.copy_path, race.base_commit)
                if stats is not None:
                    added, removed, files = stats
                    if files > 0 or session.last_run is not None:
                        entry.added, entry.removed, entry.files = added, removed, files
            elapsed = _elapsed_seconds(session)
            if elapsed is not None:
                entry.seconds = elapsed
        cost = await self._agent.outcomes.session_cost(entry.session_id)
        if cost["estimated_usd"] is not None:
            entry.estimated_usd = cost["estimated_usd"]
        entry.limit_share = cost["limit_share"]
        return entry.metrics() != before, outcome

    async def _delete_race(self, race_id: str) -> None:
        async def _op() -> None:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                await conn.execute("DELETE FROM races WHERE id = ?", (race_id,))
                await conn.commit()

        await self._db._run_write(_op)

    async def _insert_race(self, race: _RaceRow) -> None:
        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute(
                        """
                        INSERT INTO races (
                            id, project, prompt, base_commit, kept_session_id,
                            recommended_session_id, why_recommended, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            race.id,
                            race.project,
                            race.prompt,
                            race.base_commit,
                            race.kept_session_id,
                            race.recommended_session_id,
                            race.why_recommended,
                            race.created_at,
                            race.updated_at,
                        ),
                    )
                    for entry in race.entries:
                        await conn.execute(
                            """
                            INSERT INTO race_entries (
                                race_id, session_id, position, agent_id, model_id, copy_path,
                                checks_passed, checks_failed, added, removed, files,
                                seconds, estimated_usd, limit_share, copy_removed
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                entry.race_id,
                                entry.session_id,
                                entry.position,
                                entry.agent_id,
                                entry.model_id,
                                entry.copy_path,
                                entry.checks_passed,
                                entry.checks_failed,
                                entry.added,
                                entry.removed,
                                entry.files,
                                entry.seconds,
                                entry.estimated_usd,
                                entry.limit_share,
                                int(entry.copy_removed),
                            ),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._db._run_write(_op)

    async def _save_race(self, race: _RaceRow) -> None:
        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute(
                        """
                        UPDATE races
                        SET kept_session_id = ?, recommended_session_id = ?,
                            why_recommended = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            race.kept_session_id,
                            race.recommended_session_id,
                            race.why_recommended,
                            race.updated_at,
                            race.id,
                        ),
                    )
                    for entry in race.entries:
                        await conn.execute(
                            """
                            UPDATE race_entries
                            SET checks_passed = ?, checks_failed = ?, added = ?, removed = ?,
                                files = ?, seconds = ?, estimated_usd = ?, limit_share = ?,
                                copy_removed = ?
                            WHERE race_id = ? AND session_id = ?
                            """,
                            (
                                entry.checks_passed,
                                entry.checks_failed,
                                entry.added,
                                entry.removed,
                                entry.files,
                                entry.seconds,
                                entry.estimated_usd,
                                entry.limit_share,
                                int(entry.copy_removed),
                                entry.race_id,
                                entry.session_id,
                            ),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._db._run_write(_op)

    async def _load_race(self, race_id: str) -> _RaceRow | None:
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute("SELECT * FROM races WHERE id = ?", (race_id,)) as cur:
                row = await cur.fetchone()
            if row is None:
                return None
            async with conn.execute(
                "SELECT * FROM race_entries WHERE race_id = ? ORDER BY position ASC",
                (race_id,),
            ) as cur:
                entries = [_row_to_entry(entry) for entry in await cur.fetchall()]
        return _RaceRow(
            id=str(row["id"]),
            project=str(row["project"]),
            prompt=str(row["prompt"]),
            base_commit=str(row["base_commit"]),
            kept_session_id=row["kept_session_id"],
            recommended_session_id=row["recommended_session_id"],
            why_recommended=row["why_recommended"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            entries=entries,
        )

    async def _load_all(self) -> list[_RaceRow]:
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute("SELECT * FROM races ORDER BY created_at ASC") as cur:
                race_rows = await cur.fetchall()
            async with conn.execute(
                "SELECT * FROM race_entries ORDER BY race_id ASC, position ASC"
            ) as cur:
                by_race: dict[str, list[_EntryRow]] = {}
                for row in await cur.fetchall():
                    entry = _row_to_entry(row)
                    by_race.setdefault(entry.race_id, []).append(entry)
        return [
            _RaceRow(
                id=str(row["id"]),
                project=str(row["project"]),
                prompt=str(row["prompt"]),
                base_commit=str(row["base_commit"]),
                kept_session_id=row["kept_session_id"],
                recommended_session_id=row["recommended_session_id"],
                why_recommended=row["why_recommended"],
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
                entries=by_race.get(str(row["id"]), []),
            )
            for row in race_rows
        ]
