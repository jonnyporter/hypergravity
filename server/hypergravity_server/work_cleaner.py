"""Moves verified session copies to the Trash after the project's auto-Trash interval."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from . import packing
from .git_run import GitProblem
from .projects import Projects
from .work_details import moment

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

_SWEEP_INTERVAL = 300.0


def auto_trash_at(landed_at: str | None, hours: int | None) -> str | None:
    """Returns the UTC timestamp when a landed copy becomes eligible for Trash, or `None`."""
    if not landed_at or hours is None or hours < 1:
        return None
    at = moment(landed_at)
    if at is None:
        return None
    return (at.astimezone(UTC) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_due(landed_at: str | None, hours: int | None, *, now: datetime | None = None) -> bool:
    """Whether a landed copy has reached its auto-Trash deadline."""
    deadline = auto_trash_at(landed_at, hours)
    if deadline is None:
        return False
    due = moment(deadline)
    if due is None:
        return False
    current = now.astimezone(UTC) if now is not None else datetime.now(UTC)
    return current >= due.astimezone(UTC)


class WorkCleaner:
    """Periodically moves landed, verified session copies to the Trash."""

    def __init__(
        self,
        agent: AgentRunner,
        projects: Projects,
        keeper: WorkKeeper,
        *,
        lock_for: Callable[[str], asyncio.Lock] | None = None,
        interval: float = _SWEEP_INTERVAL,
    ) -> None:
        self._agent = agent
        self._projects = projects
        self._keeper = keeper
        self._lock_provider = lock_for
        self._interval = interval
        self._locks: dict[str, asyncio.Lock] = {}
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="hypergravity-work-cleaner")

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        cursor = 0
        next_pass = time.monotonic() + self._interval
        while True:
            try:
                await self.sweep_once()
            except Exception:
                logger.exception("Auto-Trash sweep failed")
            if time.monotonic() >= next_pass:
                try:
                    end = await asyncio.to_thread(packing.batch, self._agent.db.db_path, cursor)
                    cursor = end or 0
                    if end is None:
                        next_pass = time.monotonic() + 86400
                except (OSError, sqlite3.Error):
                    pass  # Retry after the next sweep when the disk or writer is free.
            await asyncio.sleep(self._interval)

    def _lock(self, session_id: str) -> asyncio.Lock:
        if self._lock_provider is not None:
            return self._lock_provider(session_id)
        return self._locks.setdefault(session_id, asyncio.Lock())

    def _is_ready(self, session_id: str) -> bool:
        if self._keeper.is_paused(session_id) or self._agent.is_running(session_id):
            return False
        record = self._keeper.record_of(session_id)
        if record is None or not record.is_copy:
            return False
        live = self._keeper.live(session_id)
        if live.landing is not None or live.checking is not None:
            return False
        root = record.root or record.folder
        if not root or not os.path.isdir(root):
            return False
        facts = record.facts
        return bool(
            facts is not None
            and facts.is_in_main
            and facts.landed.is_complete
            and facts.landed.missing == 0
            and facts.landed.at
        )

    async def sweep_once(self, *, now: datetime | None = None) -> list[str]:
        """Moves every due, verified copy to the Trash and returns their session IDs."""
        current = now.astimezone(UTC) if now is not None else datetime.now(UTC)
        trashed: list[str] = []
        for session_id in list(self._keeper.records):
            if not self._is_ready(session_id):
                continue
            async with self._lock(session_id):
                if not self._is_ready(session_id):
                    continue
                session = await self._agent.db.get_session(session_id)
                if session is None or session.copy_of is None or not session.is_in_copy:
                    continue
                record = self._keeper.record_of(session_id)
                if record is None or record.facts is None:
                    continue
                hours = self._projects.of(self._keeper.project_of(session)).auto_trash_hours
                if not is_due(record.facts.landed.at, hours, now=current):
                    continue
                try:
                    await self._keeper.lander.clean_up(session, always_trash=True)  # type: ignore[call-arg]
                except (GitProblem, OSError) as exc:
                    logger.debug("Skipped auto-Trash for %s: %s", session_id, type(exc).__name__)
                    continue
                trashed.append(session_id)
        return trashed
