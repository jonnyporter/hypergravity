"""What a person has chosen for a project, kept for each one.

A project is the main folder of a repository, or a folder without Git. All the sessions in it share
these choices, also the ones that work in a copy of their own.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from .db import Database

MAX_ROUNDS = 3


def clamp_rounds(value: int) -> int:
    return max(0, min(MAX_ROUNDS, value))


class ChosenCheck(BaseModel):
    """Runs by its id for as long as it is found in the project, and by its command after that. So
    one whose script is gone fails instead of vanishing."""

    id: str
    name: str
    command: str
    # Below the root of the repository.
    folder: str = ""


class AllowedTool(BaseModel):
    """An MCP tool allowed for a project while its schema hash matches."""

    server_id: str
    tool_name: str
    schema_hash: str


class Project(BaseModel):
    # Commands that no session here asks about any more, exactly as they were written.
    always_allowed: list[str] = Field(default_factory=list)
    # MCP tools allowed without asking while their schema hash matches.
    always_allowed_tools: list[AllowedTool] = Field(default_factory=list)
    lands_by: Literal["merge", "pull_request"] = "merge"
    checks: list[ChosenCheck] = Field(default_factory=list)
    # They run when a run ends with changes.
    checks_by_itself: bool = True
    # Automatic fix rounds after eligible failed checks, 0 to 3.
    rounds: int = MAX_ROUNDS

    @field_validator("rounds", mode="before")
    @classmethod
    def _reject_bool_rounds(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("rounds must be an integer")
        return value

    @field_validator("rounds")
    @classmethod
    def _clamp_rounds(cls, value: int) -> int:
        return clamp_rounds(value)
    # `None` disables auto-Trash; otherwise hours after landing (>= 1).
    auto_trash_hours: int | None = 24
    strip_agent_names: bool = False
    fetch_before_merge: bool = True
    # Hook name -> approved SHA-256 hex digest.
    approved_hooks: dict[str, str] = Field(default_factory=dict)
    host_kind: Literal["github", "gitlab", "forgejo"] | None = None
    host_account: str | None = None
    branch_style: str | None = None

    @field_validator("auto_trash_hours", mode="before")
    @classmethod
    def _valid_auto_trash_hours(cls, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError("auto_trash_hours must be None or an integer >= 1")
        return value


class Projects:
    """All of them, in memory and in the database."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._known: dict[str, Project] = {}
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        found = await self._db.load_projects()
        self._known = {path: Project.model_validate_json(data) for path, data in found.items()}

    def of(self, path: str) -> Project:
        return self._known.get(path) or Project()

    async def change(self, path: str, **values: Any) -> Project:
        async with self._lock:
            changed = Project.model_validate({**self.of(path).model_dump(), **values})
            await self._db.save_project(path, changed.model_dump_json(exclude_defaults=True))
            self._known[path] = changed
            return changed

    async def update(self, path: str, mutate: Callable[[Project], Project]) -> Project:
        """Applies `mutate` to the current project state and saves changes under `_lock`."""
        async with self._lock:
            current = self.of(path)
            changed = Project.model_validate(mutate(current.model_copy(deep=True)))
            if changed == current:
                return current
            await self._db.save_project(path, changed.model_dump_json(exclude_defaults=True))
            self._known[path] = changed
            return changed

    async def reload(self, path: str) -> Project:
        """Refreshes one project from SQLite under the write lock."""
        async with self._lock:
            found = await self._db.load_projects()
            if path in found:
                self._known[path] = Project.model_validate_json(found[path])
            else:
                self._known.pop(path, None)
            return self.of(path)
