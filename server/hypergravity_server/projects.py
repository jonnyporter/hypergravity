"""What a person has chosen for a project, kept for each one.

A project is the main folder of a repository, or a folder without Git. All the sessions in it share
these choices, also the ones that work in a copy of their own.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .db import Database


class ChosenCheck(BaseModel):
    """Runs by its id for as long as it is found in the project, and by its command after that. So
    one whose script is gone fails instead of vanishing."""

    id: str
    name: str
    command: str
    # Below the root of the repository.
    folder: str = ""


class Project(BaseModel):
    # Commands that no session here asks about any more, exactly as they were written.
    always_allowed: list[str] = Field(default_factory=list)
    lands_by: Literal["merge", "pull_request"] = "merge"
    checks: list[ChosenCheck] = Field(default_factory=list)
    # They run when a run ends with changes.
    checks_by_itself: bool = True


class Projects:
    """All of them, in memory and in the database."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._known: dict[str, Project] = {}

    async def start(self) -> None:
        found = await self._db.load_projects()
        self._known = {path: Project.model_validate_json(data) for path, data in found.items()}

    def of(self, path: str) -> Project:
        return self._known.get(path) or Project()

    async def change(self, path: str, **values: Any) -> Project:
        changed = Project.model_validate({**self.of(path).model_dump(), **values})
        self._known[path] = changed
        await self._db.save_project(path, changed.model_dump_json(exclude_defaults=True))
        return changed
