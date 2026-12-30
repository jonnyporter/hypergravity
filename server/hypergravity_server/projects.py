"""What a person has chosen for a project, kept for each one.

A project is the main folder of a repository, or a folder without Git. All the sessions in it share
these choices, also the ones that work in a copy of their own.
"""

from __future__ import annotations

import asyncio
import os
import time
import unicodedata
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from .db import Database
from .models import RepoKind

MAX_ROUNDS = 3


def is_git_name(name: str) -> bool:
    plain = "".join(
        ch for ch in unicodedata.normalize("NFKC", name) if unicodedata.category(ch) != "Cf"
    )
    if os.sep == "\\":
        # Windows leaves out what ends a name there, and has a short name for each long one.
        return plain.rstrip(". ").casefold() in (".git", "git~1")
    return plain.casefold() == ".git"


def normalize_rel_path(value: str) -> str:
    if "\0" in value or not value:
        raise ValueError("rel_path must not be empty or contain null bytes.")
    raw = unicodedata.normalize("NFC", value)
    if os.sep == "\\":
        raw = raw.replace("\\", "/")
        if ":" in raw:
            raise ValueError("rel_path must be relative.")
    if raw.startswith("/"):
        raise ValueError("rel_path must be relative.")
    parts = raw.split("/")
    if any(part == ".." for part in parts):
        raise ValueError("rel_path must not contain '..'.")
    clean = [part for part in parts if part not in ("", ".")]
    if any(is_git_name(part) for part in clean):
        raise ValueError("rel_path cannot enter .git.")
    return "/".join(clean) if clean else "."


class ProjectRepo(BaseModel):
    """One repository or plain folder configured inside a project. Per-repo checks stay in
    `Projects.of(repo.path).checks`."""

    id: str
    name: str
    rel_path: str
    path: str
    kind: RepoKind = "git"
    target: str | None = None
    remote: str | None = None
    read_only: bool = False
    parent_repo_id: str | None = None

    @field_validator("rel_path")
    @classmethod
    def _clean_rel_path(cls, value: str) -> str:
        return normalize_rel_path(value)


class ProjectRepoChoice(BaseModel):
    """Selection update for one repository inside a project."""

    id: str | None = None
    rel_path: str
    included: bool = True
    read_only: bool = False
    target: str | None = None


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


class HostBinding(BaseModel):
    host_kind: Literal["github", "gitlab", "forgejo", "bitbucket"] | None = None
    host_account: str | None = None
    host_url: str | None = None
    tracker_kind: str | None = None
    tracker_project: str | None = None
    tracker_url: str | None = None
    tracker_account: str | None = None


class SavedView(BaseModel):
    scope: Literal["issues", "open", "mine", "review"]
    query: str = Field(max_length=200)

    @field_validator("query")
    @classmethod
    def clean_query(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("query")
        return value.strip()


class Project(HostBinding):
    saved_views: list[SavedView] = Field(default_factory=list)
    def bitbucket_binding(self) -> tuple[str | None, str | None]:
        # An explicit host takes precedence. Never combine one key's account with another origin.
        if self.tracker_kind == "bitbucket" and not (self.host_url or self.host_account):
            return self.tracker_url, self.tracker_account
        return self.host_url, self.host_account

    # Commands that no session here asks about any more, exactly as they were written.
    always_allowed: list[str] = Field(default_factory=list)
    allowed_since: dict[str, float] = Field(default_factory=dict)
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
    pinned: bool = False
    archived: bool = False
    copy_folders: list[str] = Field(default_factory=list)
    checkpoint_ignored: list[str] = Field(default_factory=list)
    fetch_before_merge: bool = True
    # Hook name -> approved SHA-256 hex digest.
    approved_hooks: dict[str, str] = Field(default_factory=dict)
    # Action id -> approved SHA-256 trust hash.
    approved_actions: dict[str, str] = Field(default_factory=dict)
    # Layout side ("create" or "remove") -> approved SHA-256 trust hash.
    approved_layout: dict[str, str] = Field(default_factory=dict)
    # Default copy mode read from t3.json when the caller does not override it.
    default_env_mode: Literal["copy", "folder"] | None = None
    branch_style: str | None = None
    repos: list[ProjectRepo] = Field(default_factory=list)

    def with_commands(self, added: list[str], removed: set[str]) -> Project:
        commands = [command for command in self.always_allowed if command not in removed]
        dates = {command: self.allowed_since[command] for command in commands if command in self.allowed_since}
        for command in added:
            if command not in commands:
                commands.append(command)
                dates[command] = time.time()
        return self.model_copy(update={"always_allowed": commands, "allowed_since": dates})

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
