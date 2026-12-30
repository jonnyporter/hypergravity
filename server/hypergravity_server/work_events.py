"""A shared, read-only window on work transitions. Never forward a session event."""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections import deque
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .db import Database
from .files.hiding import without_secrets
from .models import SessionSummary, Work, WorkState, title_for

Kind = Literal["needs_you", "finished", "check_failed", "ready", "in_main"]
RESOURCE = "hypergravity://sessions/events"
_BLOCK = 1 << 26


class EventWait(BaseModel):
    model_config = ConfigDict(extra="forbid")

    since: int | None = Field(None, ge=0, le=(1 << 53) - 1)
    timeout: int = Field(60, ge=0, le=60)
    project: str | None = Field(None, max_length=4096)
    kind: Kind | None = None

    @field_validator("project")
    @classmethod
    def root(cls, path: str | None) -> str | None:
        if path is None:
            return None
        if not os.path.isabs(path) or "\0" in path:
            raise ValueError("Expected an absolute project folder.")
        return os.path.normcase(os.path.normpath(path))


def transitions(previous: Work | None, work: Work) -> list[Kind]:
    changed = not previous or (previous.state, previous.why) != (work.state, work.why)
    kinds: list[Kind] = []
    if work.state == "needs_you" and (changed or previous is not None and previous.event_id != work.event_id):
        kinds.append("needs_you")
    if work.state == "ready" and changed:
        kinds.append("ready")
    if work.why == "in_main" and changed:
        kinds.append("in_main")
    before = previous.checks if previous else None
    checks = work.checks
    if checks and checks.state == "failed":
        if not before or before.state != "failed" or (before.at, before.failed) != (checks.at, checks.failed):
            kinds.append("check_failed")
    elif work.why == "checks_failed" and changed:
        kinds.append("check_failed")
    return kinds


class WorkEvents:
    def __init__(self, db: Database, capacity: int = 256) -> None:
        self._db = db
        self._history: deque[tuple[str, dict[str, Any]]] = deque(maxlen=capacity)
        self._lock = asyncio.Lock()
        self._publishing = asyncio.Lock()
        self._changed = asyncio.Event()
        self._cursor = self._floor = self._end = 0
        self._dirty = False
        self.listeners = 0
        self._closing = False

    def close(self) -> None:
        self._closing = True
        self._changed.set()

    def listening(self) -> bool:
        return self.listeners > 0

    def idle_change(self) -> None:
        # No timer, task, title scan or disk write for unattended sessions.
        if self._end and not self.listeners:
            self._dirty = True

    async def _reserve(self, count: int) -> None:
        if self._cursor + count < self._end:
            return
        start = await self._db.reserve_event_numbers(_BLOCK)
        if start != self._end:
            self._history.clear()
            self._floor = start
        self._cursor = start
        self._end = start + _BLOCK

    async def _title(self, session: SessionSummary) -> str:
        # A default title may be the opening sentence of a private message.
        try:
            if not self._db.prepare_search:
                return ""
            await self._db.prepare_search(session.id)
            title = without_secrets(self._db.scrub_search(session.id, session.title))
            if title != session.title or not re.fullmatch(r"[\w .,'’()#+-]{1,120}", title):
                return ""
            first = await self._db.first_user_text(session.id, typed_only=True)
            if first and title in (title_for(first), title_for(self._db.scrub_search(session.id, first))):
                return ""
            return title
        except Exception:
            return ""

    async def publish(self, session: SessionSummary, project: str, state: WorkState, kinds: list[Kind]) -> None:
        if not kinds:
            return
        async with self._publishing:
            title = await self._title(session)
            async with self._lock:
                await self._reserve(len(kinds))
            for kind in kinds:
                if len(self._history) == self._history.maxlen:
                    self._floor = self._history.popleft()[1]["number"]
                self._cursor += 1
                self._history.append((project, {
                    "number": self._cursor, "kind": kind, "session_id": session.id, "title": title, "state": state,
                }))
            self._changed.set()
            self._changed = asyncio.Event()

    async def wait(self, query: EventWait) -> dict[str, Any]:
        self.listeners += 1
        try:
            deadline = time.monotonic() + query.timeout
            async with self._lock:
                await self._reserve(1)
                if self._dirty:
                    self._dirty = False
                    self._cursor += 1
                    self._floor = self._cursor
                    self._history.clear()
                since = query.since if query.since is not None else self._cursor
            while True:
                missed = since < self._floor or since > self._cursor
                events = [
                    row for project, row in self._history
                    if row["number"] > since and (not query.project or os.path.normcase(project) == query.project)
                    and (not query.kind or query.kind == row["kind"])
                ]
                left = deadline - time.monotonic()
                if missed or events or left <= 0 or self._closing:
                    return {"cursor": self._cursor, "missed": missed, "events": events}
                since = self._cursor
                try:
                    async with asyncio.timeout(left):
                        await self._changed.wait()
                except TimeoutError:
                    pass
        finally:
            self.listeners -= 1
