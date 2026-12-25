"""What a person has chosen for a project: checks, commands that need no more asking, how work lands.

A project is the main folder of a repository, with all the copies that were made of it, or simply
a folder where there is no Git."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .db import Database


class Project(BaseModel):
    # Commands that no session here asks about any more, exactly as they were written.
    always_allowed: list[str] = Field(default_factory=list)
    lands_by: Literal["merge", "pull_request"] = "merge"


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
