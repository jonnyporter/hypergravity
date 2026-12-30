"""Manual project checkpoints backed by the engine's secret-safe saved states."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, field_validator

from . import git_merge, words
from .engine import Engine, EngineProblem
from .files.hiding import looks_secret
from .git_run import ask, is_plain
from .git_work import project_of, unmerged

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

_MOST_FILES = 2000


class CheckpointNotFound(RuntimeError):
    """The requested checkpoint does not exist in this project."""


class CheckpointConflict(RuntimeError):
    """A restore cannot run while work or a merge is active in this project."""


class Checkpoint(BaseModel):
    id: str
    title: str
    kind: Literal["by_hand", "by_itself", "before"]
    at: str
    branch: str
    tree: str
    ignored: list[str] = Field(default_factory=list)
    files: int


class CheckpointList(BaseModel):
    checkpoints: list[Checkpoint]


class CheckpointChange(BaseModel):
    path: str
    kind: Literal["changed", "created", "removed"]


class CheckpointPreview(BaseModel):
    tree: str | None = None
    changes: list[CheckpointChange]
    cannot_restore: list[str] = Field(default_factory=list)
    branch_moved: bool


class CheckpointRestore(BaseModel):
    files: list[str]
    moved_aside: list[str]
    moved_to: str | None = None
    before: Checkpoint


class SaveCheckpointRequest(BaseModel):
    ignored: list[str] | None = Field(default=None, max_length=100)
    label: str | None = Field(default=None, max_length=120)


class PreviewCheckpointRequest(BaseModel):
    files: list[str] | None = Field(default=None, min_length=1, max_length=_MOST_FILES)

    @field_validator("files")
    @classmethod
    def _relative_paths(cls, value: list[str] | None) -> list[str] | None:
        return _validate_files(value)


class RestoreCheckpointRequest(BaseModel):
    files: list[str] | None = Field(default=None, min_length=1, max_length=_MOST_FILES)
    is_undo: bool = False

    @field_validator("files")
    @classmethod
    def _relative_paths(cls, value: list[str] | None) -> list[str] | None:
        return _validate_files(value)


def _validate_files(files: list[str] | None) -> list[str] | None:
    if files is None:
        return None
    for item in files:
        parsed = PurePosixPath(item)
        if not item or "\0" in item or parsed.is_absolute() or ".." in parsed.parts or not parsed.parts or not is_plain(item):
            raise ValueError("File paths must be relative to the project.")
    return files


def _is_inside(path: str, root: str) -> bool:
    return Path(os.path.realpath(path)).is_relative_to(Path(root))


async def _ignored(root: str, names: list[str]) -> list[str]:
    if not names:
        return []
    for name in names:
        file = Path(root) / name
        if (
            not name or len(name) > 1024 or name != name.strip() or ".." in name or looks_secret(name)
            or any(ord(c) < 32 for c in name) or ".git" in name.lower().split("/")
            or Path(name).is_absolute() or Path(name).as_posix() != name or not is_plain(name)
            or os.path.realpath(file) != str(file) or (file.exists() and not file.is_file())
        ):
            raise CheckpointConflict(words.CHECKPOINT_IGNORED)
    answer = await ask(root, "check-ignore", "--stdin", "-z", given="\0".join(names) + "\0")
    if not answer or set(answer.rstrip("\0").split("\0")) != set(names):
        raise CheckpointConflict(words.CHECKPOINT_IGNORED)
    return list(dict.fromkeys(names))


async def _is_git_busy(root: str) -> bool:
    if await git_merge.is_merging(root):
        return True
    for name in ("CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if await ask(root, "rev-parse", "--verify", "--quiet", name) is not None:
            return True
    for name in ("rebase-merge", "rebase-apply"):
        place = await ask(root, "rev-parse", "--path-format=absolute", "--git-path", name)
        if place and Path(place).is_dir():
            return True
    return bool(await unmerged(root))


class WorkCheckpoints:
    def __init__(self, agent: AgentRunner, engine: Engine, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._engine = engine
        self._keeper = keeper
        self._locks: dict[str, asyncio.Lock] = {}
        self._restoring: set[str] = set()

    def is_restoring(self, path: str) -> bool:
        """Whether a checkpoint restore is active for `path` or an enclosing project root."""
        if not self._restoring or not path:
            return False
        canonical = Path(os.path.realpath(path))
        return any(canonical.is_relative_to(Path(root)) for root in self._restoring)

    async def listed(self, path: str) -> CheckpointList:
        root = await project_of(path)
        answer = await self._ask("saved", path=root, limit=60)
        return CheckpointList(checkpoints=[Checkpoint(**state) for state in answer["states"]])

    async def save(self, path: str, label: str | None = None, ignored: list[str] | None = None) -> Checkpoint:
        root = await project_of(path)
        cleaned = (label or "").strip() or None
        projects = self._keeper._chosen
        names = await _ignored(root, projects.of(root).checkpoint_ignored if ignored is None else ignored)
        saved = Checkpoint(**await self._ask("save", path=root, label=cleaned, ignored=names, limit=120))
        if any(name not in saved.ignored and (Path(root) / name).exists() for name in names):
            raise CheckpointConflict(words.CHECKPOINT_MISSING)
        if ignored is not None:
            await projects.change(root, checkpoint_ignored=names)
        return saved

    async def preview(self, path: str, checkpoint_id: str, files: list[str] | None = None) -> CheckpointPreview:
        root = await project_of(path)
        answer = await self._ask("look_back", path=root, state=checkpoint_id, files=files, limit=120)
        chosen = self._keeper._chosen.of(root).checkpoint_ignored
        missing = sorted(set(chosen).difference(answer.get("ignored", [])) | set(answer.get("missing", [])))
        return CheckpointPreview(**answer, cannot_restore=missing)

    async def restore(
        self, path: str, checkpoint_id: str, files: list[str] | None = None, *, is_undo: bool = False,
        expected_tree: str | None = None,
        review_again: Callable[[], Awaitable[None]] | None = None,
    ) -> CheckpointRestore:
        root = await project_of(path)
        pending = False

        def finished() -> None:
            self._restoring.discard(root)
            self._look_soon_in(root)

        def cancelled(answer: asyncio.Future[dict[str, Any]]) -> None:
            nonlocal pending
            pending = True

            def settled(reply: asyncio.Future[dict[str, Any]]) -> None:
                if not reply.cancelled():
                    reply.exception()  # The caller has already left.
                finished()

            answer.add_done_callback(settled)

        async with self._locks.setdefault(root, asyncio.Lock()):
            if self.is_restoring(root):
                raise CheckpointConflict(words.RESTORE_IN_PROGRESS)
            await self._ensure_idle(root)
            if not expected_tree and review_again:
                # Older engines lack the sealed tree comparison. Recheck under the project lock.
                await review_again()
            self._restoring.add(root)
            try:
                answer = await self._ask(
                    "go_back", path=root, state=checkpoint_id, files=files, is_undo=is_undo,
                    limit=120, on_cancel_pending=cancelled,
                    **({"tree": expected_tree} if expected_tree else {}),
                )
            finally:
                if not pending:
                    finished()
        return CheckpointRestore(**answer)

    def _look_soon_in(self, root: str) -> None:
        for session_id, record in list(self._keeper.records.items()):
            if (record.folder and _is_inside(record.folder, root)) or (record.project and _is_inside(record.project, root)):
                self._keeper.look_soon(session_id)

    async def _ensure_idle(self, root: str) -> None:
        sessions = await self._agent.db.list_sessions()
        if any(self._agent.is_running(session.id) and _is_inside(session.workspace_path, root) for session in sessions):
            raise CheckpointConflict(words.PROJECT_BUSY)
        if self._keeper.lander.is_busy(root):
            raise CheckpointConflict(words.MERGE_IN_PROGRESS)
        if await _is_git_busy(root):
            raise CheckpointConflict(words.MERGE_IN_PROGRESS)
        # Re-fetch sessions after awaiting Git so newly created or moved sessions cannot slip through.
        sessions = await self._agent.db.list_sessions()
        known_ids = {session.id for session in sessions}
        if any(self._agent.is_running(session.id) and _is_inside(session.workspace_path, root) for session in sessions):
            raise CheckpointConflict(words.PROJECT_BUSY)
        if any(
            self._agent.is_running(session_id) and record.folder and _is_inside(record.folder, root)
            for session_id, record in self._keeper.records.items()
            if session_id not in known_ids
        ):
            raise CheckpointConflict(words.PROJECT_BUSY)
        if self._keeper.lander.is_busy(root):
            raise CheckpointConflict(words.MERGE_IN_PROGRESS)

    async def _ask(self, what: str, **given: Any) -> dict[str, Any]:
        try:
            return await self._engine.ask(what, **given)
        except EngineProblem as exc:
            if exc.why == "no_state":
                raise CheckpointNotFound(words.NO_SUCH_CHECKPOINT) from exc
            raise
