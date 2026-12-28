"""Split plans that run independent parts side by side and merge as one."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import stat
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import aiosqlite
from pydantic import BaseModel, Field, field_validator

from . import git_merge, git_work, words
from .agents import LOCAL_AGENT
from .config import get_memory_telemetry, normalize_worker_settings
from .db import utc_now
from .files import text as texts
from .files.hiding import Values, has_secret, without_secrets
from .files.net import get_global_values
from .files.where import LARGEST, bring_keys, files_with_keys
from .git_run import GitProblem, ask, run
from .models import (
    AgentID,
    AgentMode,
    ReasoningEffort,
    SandboxPolicy,
    SessionSummary,
    Work,
    WorkGroup,
    WorkStep,
    title_for,
)
from .pacing import Piece
from .work import WorkRecord, _event_id, order_of
from .work_details import line_of

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

# A file that is only in the cloud. Reading it would load it.
_IS_ELSEWHERE = 0x40000000
_LOW_MEMORY_GB = 6.0
_MERGE_TRIES = 3
_TERMINAL_NEEDS_YOU = frozenset(
    {
        "failed",
        "checks_failed",
        "clash",
        "guard",
        "limit",
        "stopped",
        "not_landed",
        "lost",
        "tests_bent",
    }
)
_BAD_OUTCOMES = frozenset({"error", "stopped", "cut_off", "turn_limit", "interrupted", "empty"})
_HARD_WORDS = re.compile(
    r"\b(architect\w*|auth\w*|debug\w*|integrat\w*|migrat\w*|refactor\w*|rewrite|security|race|concurrency)\b",
    re.IGNORECASE,
)
_PATH_HINT = re.compile(
    r"(?<![A-Za-z0-9_./:-])((?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,12})(?![A-Za-z0-9_/-])"
)
_VERSION_RE = re.compile(r"^v?\d+(?:\.\d+)+$", re.IGNORECASE)

GroupState = Literal["draft", "working", "ready", "landing", "landed", "failed"]
PartStage = Literal["draft", "waiting", "working", "ready", "merged", "landed", "failed"]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS plan_groups (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    title TEXT NOT NULL,
    target TEXT NOT NULL,
    integration_branch TEXT NOT NULL,
    integration_copy TEXT,
    base_commit TEXT,
    state TEXT NOT NULL DEFAULT 'draft',
    line TEXT NOT NULL DEFAULT '',
    source_session_id TEXT,
    agent_mode TEXT NOT NULL DEFAULT 'agent',
    sandbox_policy TEXT NOT NULL DEFAULT 'workspace',
    reasoning_effort TEXT NOT NULL DEFAULT 'medium',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- No foreign key on sessions so group history survives archival or manual deletion.
CREATE TABLE IF NOT EXISTS plan_parts (
    id TEXT NOT NULL,
    group_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    session_id TEXT,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    model_id TEXT NOT NULL DEFAULT 'default',
    branch_name TEXT,
    copy_path TEXT,
    touches_json TEXT NOT NULL DEFAULT '[]',
    after_json TEXT NOT NULL DEFAULT '[]',
    stage TEXT NOT NULL DEFAULT 'draft',
    PRIMARY KEY (group_id, id),
    FOREIGN KEY (group_id) REFERENCES plan_groups(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_plan_parts_session
    ON plan_parts(session_id);
"""


class GroupNotFound(RuntimeError):
    """No split plan exists with this ID."""


class GroupConflict(RuntimeError):
    """The split plan operation cannot proceed in the current state."""


class DraftPartInput(BaseModel):
    id: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    prompt: str | None = Field(default=None, max_length=100_000)
    agent_id: AgentID | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=200)
    touches: list[str] = Field(default_factory=list, max_length=200)
    # `None` lets propose() infer dependencies from overlapping touches; `[]` keeps it parallel.
    after: list[str] | None = Field(default=None, max_length=50)
    status: str | None = None

    @field_validator("title")
    @classmethod
    def _non_blank_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Part title cannot be empty.")
        return cleaned


class ProposeGroupRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=100)
    project: str | None = Field(default=None, max_length=4096)
    title: str | None = Field(default=None, max_length=200)
    target: str | None = Field(default=None, max_length=200)
    plan_steps: list[DraftPartInput] | None = Field(default=None, max_length=50)
    agent_mode: AgentMode = "agent"
    sandbox_policy: SandboxPolicy = "workspace"
    reasoning_effort: ReasoningEffort = "medium"


class CreateGroupRequest(BaseModel):
    project: str = Field(min_length=1, max_length=4096)
    title: str = Field(min_length=1, max_length=200)
    target: str | None = Field(default=None, max_length=200)
    source_session_id: str | None = Field(default=None, max_length=100)
    agent_mode: AgentMode = "agent"
    sandbox_policy: SandboxPolicy = "workspace"
    reasoning_effort: ReasoningEffort = "medium"
    parts: list[DraftPartInput] = Field(min_length=1, max_length=50)

    @field_validator("title")
    @classmethod
    def _non_blank_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Group title cannot be empty.")
        return cleaned


class UpdateGroupRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    target: str | None = Field(default=None, min_length=1, max_length=200)
    agent_mode: AgentMode | None = None
    sandbox_policy: SandboxPolicy | None = None
    reasoning_effort: ReasoningEffort | None = None
    parts: list[DraftPartInput] | None = Field(default=None, min_length=1, max_length=50)

    @field_validator("title")
    @classmethod
    def _non_blank_optional_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Group title cannot be empty.")
        return cleaned


class GroupPart(BaseModel):
    id: str
    session_id: str | None = None
    title: str
    prompt: str
    agent_id: str
    model_id: str = "default"
    touches: list[str] = Field(default_factory=list)
    after: list[str] = Field(default_factory=list)
    stage: PartStage = "draft"
    clash_with: list[str] = Field(default_factory=list)


class GroupSummary(BaseModel):
    id: str
    project: str
    title: str
    target: str
    integration_branch: str
    state: GroupState
    line: str
    waiting_for_memory: int = 0
    parts: list[GroupPart] = Field(default_factory=list)
    error: str | None = None
    source_session_id: str | None = None


@dataclass
class _PartRow:
    id: str
    group_id: str
    position: int
    session_id: str | None
    title: str
    prompt: str
    agent_id: str
    model_id: str
    branch_name: str | None
    copy_path: str | None
    touches: list[str]
    after: list[str]
    stage: PartStage

    def to_model(self, clash_with: list[str]) -> GroupPart:
        return GroupPart(
            id=self.id,
            session_id=self.session_id,
            title=self.title,
            prompt=self.prompt,
            agent_id=self.agent_id,
            model_id=self.model_id,
            touches=list(self.touches),
            after=list(self.after),
            stage=self.stage,
            clash_with=clash_with,
        )


@dataclass
class _GroupRow:
    id: str
    project: str
    title: str
    target: str
    integration_branch: str
    integration_copy: str | None
    base_commit: str | None
    state: GroupState
    line: str
    source_session_id: str | None
    agent_mode: AgentMode
    sandbox_policy: SandboxPolicy
    reasoning_effort: ReasoningEffort
    error: str | None
    created_at: str
    updated_at: str
    parts: list[_PartRow]

    def to_model(self) -> GroupSummary:
        clashes = _compute_clashes(self.parts)
        return GroupSummary(
            id=self.id,
            project=self.project,
            title=self.title,
            target=self.target,
            integration_branch=self.integration_branch,
            state=self.state,
            line=self.line,
            waiting_for_memory=len(_held_for_memory(self.parts)) if self.state == "working" else 0,
            parts=[part.to_model(clashes.get(part.id, [])) for part in self.parts],
            error=self.error,
            source_session_id=self.source_session_id,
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
        return without_secrets(values.out_of(text))
    shared_entries = (
        shared.snapshot_with_version()[1]
        if hasattr(shared, "snapshot_with_version")
        else dict(shared._names)
    )
    if not shared_entries:
        return without_secrets(values.out_of(text))
    if not values._names:
        return without_secrets(shared.out_of(text))
    combined = Values()
    combined._names = dict(values._names)
    for piece, name in shared_entries.items():
        combined._names.setdefault(piece, name)
    combined._longest_first = sorted(combined._names, key=len, reverse=True)
    return without_secrets(combined.out_of(text))


def _check_no_secret(value: str, values: Values) -> None:
    if _scrub(value, values) != value or has_secret(value):
        raise GroupConflict(words.GROUP_SECRET_IN_FIELD)


def _normalize_touch(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = re.sub(r"/{2,}", "/", cleaned).strip("/")
    if not cleaned or cleaned == "." or ".." in cleaned.split("/"):
        return ""
    return cleaned


def _clean_touches(paths: list[str]) -> list[str]:
    found: list[str] = []
    for raw in paths:
        norm = _normalize_touch(raw)
        if norm and norm not in found:
            found.append(norm)
    return found


def _infer_touches(title: str, prompt: str) -> list[str]:
    found: list[str] = []
    for text in (title, prompt):
        for match in _PATH_HINT.finditer(text):
            start = match.start(1)
            prefix = text[max(0, start - 3) : start]
            if prefix.endswith("://"):
                continue
            candidate = match.group(1)
            if _VERSION_RE.fullmatch(candidate):
                continue
            norm = _normalize_touch(candidate)
            if norm and norm not in found:
                found.append(norm)
    return found


def _touches_overlap(left: list[str], right: list[str]) -> bool:
    for a in left:
        for b in right:
            if a == b or a.startswith(b + "/") or b.startswith(a + "/"):
                return True
    return False


def _validate_dag(parts: list[_PartRow]) -> None:
    if not parts:
        raise GroupConflict(words.GROUP_NO_PARTS)
    ids: set[str] = set()
    for part in parts:
        if not part.id or part.id in ids:
            raise GroupConflict(words.GROUP_DUPLICATE_PART)
        ids.add(part.id)
    indegree: dict[str, int] = {part.id: 0 for part in parts}
    children: dict[str, list[str]] = {part.id: [] for part in parts}
    for part in parts:
        seen_deps: set[str] = set()
        for dep in part.after:
            if dep == part.id:
                raise GroupConflict(words.GROUP_CYCLE)
            if dep not in ids:
                raise GroupConflict(words.GROUP_BAD_DEP)
            if dep in seen_deps:
                continue
            seen_deps.add(dep)
            indegree[part.id] += 1
            children[dep].append(part.id)
    queue = deque(pid for pid, deg in indegree.items() if deg == 0)
    visited = 0
    while queue:
        current = queue.popleft()
        visited += 1
        for nxt in children[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited != len(parts):
        raise GroupConflict(words.GROUP_CYCLE)


def _ancestors_map(parts: list[_PartRow]) -> dict[str, set[str]]:
    by_id = {part.id: part for part in parts}
    cache: dict[str, set[str]] = {}

    def walk(pid: str, visiting: set[str]) -> set[str]:
        if pid in cache:
            return cache[pid]
        if pid in visiting:
            return set()
        visiting.add(pid)
        found: set[str] = set()
        part = by_id.get(pid)
        if part is not None:
            for dep in part.after:
                if dep in by_id:
                    found.add(dep)
                    found.update(walk(dep, visiting))
        visiting.discard(pid)
        cache[pid] = found
        return found

    for part in parts:
        walk(part.id, set())
    return cache


def _compute_clashes(parts: list[_PartRow]) -> dict[str, list[str]]:
    ancestors = _ancestors_map(parts)
    clashes: dict[str, list[str]] = {part.id: [] for part in parts}
    for idx, left in enumerate(parts):
        if not left.touches:
            continue
        for right in parts[idx + 1 :]:
            if not right.touches or not _touches_overlap(left.touches, right.touches):
                continue
            if left.id in ancestors[right.id] or right.id in ancestors[left.id]:
                continue
            clashes[left.id].append(right.id)
            clashes[right.id].append(left.id)
    return clashes


def _fit_now(ready: list[_PartRow], parts: list[_PartRow], low_memory: bool) -> list[_PartRow]:
    """Which parts can start now. Only a model on this Mac takes its memory: agents with a plan never wait,
    and parts with the same model share it."""
    loaded = {part.model_id for part in parts if part.agent_id == LOCAL_AGENT and part.stage == "working"}
    fitting: list[_PartRow] = []
    for part in ready:
        if part.agent_id == LOCAL_AGENT:
            if low_memory and loaded and part.model_id not in loaded:
                continue
            loaded.add(part.model_id)
        fitting.append(part)
    return fitting


def _held_for_memory(parts: list[_PartRow]) -> list[_PartRow]:
    """Parts that have nothing left to wait for but room for their model."""
    if not any(part.agent_id == LOCAL_AGENT and part.stage == "working" for part in parts):
        return []
    merged = {part.id for part in parts if part.stage in ("merged", "landed")}
    return [
        part for part in parts
        if part.agent_id == LOCAL_AGENT and part.stage == "waiting" and all(dep in merged for dep in part.after)
    ]


def _group_line(row: _GroupRow) -> str:
    if row.state == "failed" and row.error:
        return line_of(row.error)
    total = len(row.parts)
    if row.state == "draft":
        return words.group_draft_line(total)
    if row.state == "landed":
        return words.group_landed_line(total, row.target)
    if row.state == "ready":
        return words.group_ready_line(total)
    if row.state == "landing":
        return words.group_landing_line(row.target)
    working = sum(part.stage == "working" for part in row.parts)
    waiting_parts = [part for part in row.parts if part.stage == "waiting"]
    merged = sum(part.stage in ("merged", "landed") for part in row.parts)
    failed = sum(part.stage == "failed" for part in row.parts)
    by_id = {part.id: part for part in row.parts}
    pieces: list[str] = []
    if working:
        pieces.append(words.group_working_count(working))
    if held := _held_for_memory(row.parts):
        pieces.append(words.group_waiting_for_memory(len(held)))
        waiting_parts = [part for part in waiting_parts if part not in held]
    if waiting_parts:
        blocker = next(
            (
                by_id[dep].title
                for dep in waiting_parts[0].after
                if dep in by_id and by_id[dep].stage not in ("merged", "landed")
            ),
            None,
        )
        pieces.append(words.group_waiting_for(len(waiting_parts), blocker))
    if failed:
        pieces.append(words.group_failed_count(failed))
    if merged:
        pieces.append(words.group_merged_count(merged))
    if not pieces:
        return words.group_draft_line(total)
    return line_of(", ".join(pieces))


def _event_payload(group: GroupSummary) -> dict[str, Any]:
    return {"id": group.id, "state": group.state, "line": group.line}


def _row_to_part(row: aiosqlite.Row) -> _PartRow:
    return _PartRow(
        id=str(row["id"]),
        group_id=str(row["group_id"]),
        position=int(row["position"]),
        session_id=row["session_id"],
        title=str(row["title"]),
        prompt=str(row["prompt"]),
        agent_id=str(row["agent_id"]),
        model_id=str(row["model_id"]),
        branch_name=row["branch_name"],
        copy_path=row["copy_path"],
        touches=_decode_list(row["touches_json"]),
        after=_decode_list(row["after_json"]),
        stage=row["stage"],
    )


def _decode_list(raw: str | None) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except ValueError:
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _default_memory_gb() -> float:
    return float(get_memory_telemetry().get("memory_available_gb", 0.0))


def _normalize_part_id(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip()).strip("-")[:48]


def _clean_part_id(raw: str | None, index: int, used: set[str]) -> str:
    candidate = _normalize_part_id(raw or "")
    if not candidate:
        candidate = f"p{index + 1}"
    unique = candidate
    suffix = 2
    while unique in used:
        unique = f"{candidate[:44]}-{suffix}"
        suffix += 1
    used.add(unique)
    return unique


def _ordered_plans(ready_ids: list[str], fallback_order: list[str]) -> list[str]:
    if not ready_ids:
        return []
    rank = {agent_id: idx for idx, agent_id in enumerate(fallback_order)}
    index = {agent_id: idx for idx, agent_id in enumerate(ready_ids)}
    return sorted(ready_ids, key=lambda aid: (rank.get(aid, len(fallback_order)), index[aid]))


def _part_branch_name(integration_branch: str, part_id: str, position: int, used: set[str]) -> str:
    slug = git_work.branch_name(part_id) or f"p{position + 1}"
    room = max(4, 60 - len(integration_branch) - 1)
    candidate = git_work.branch_name(f"{integration_branch}-{slug[:room]}")
    unique = candidate
    suffix = 2
    while not unique or unique in used:
        tag = f"-{suffix}"
        unique = git_work.branch_name(f"{integration_branch}-{slug[: max(1, room - len(tag))]}{tag}")
        suffix += 1
    used.add(unique)
    return unique


def _scrub_part(part: _PartRow, values: Values) -> None:
    part.title = _scrub(part.title, values)
    part.prompt = _scrub(part.prompt, values)
    part.touches = [_scrub(path, values) for path in part.touches]


def _scrub_group(group: _GroupRow, values: Values) -> None:
    group.title = _scrub(group.title, values)
    if group.error is not None:
        group.error = _scrub(group.error, values)
    for part in group.parts:
        _scrub_part(part, values)
    group.line = _scrub(_group_line(group), values)


def _is_clean_target(target: str) -> bool:
    return bool(target) and not target.startswith("-") and " " not in target


class Groups:
    """Manages split-plan drafts, dependency-ordered execution, integration branch merges, and landing."""

    def __init__(
        self,
        agent: AgentRunner,
        keeper: WorkKeeper,
        default_model_of: Callable[[str], Awaitable[str]],
        *,
        worker_settings_of: Callable[[], dict[str, Any]] | None = None,
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        session_lock: Callable[[str], asyncio.Lock] | None = None,
        memory_available_gb: Callable[[], float] | None = None,
        on_work_changed: Callable[[str], None] | None = None,
    ) -> None:
        self._agent = agent
        self._db = agent.db
        self._keeper = keeper
        self._default_model_of = default_model_of
        self._worker_settings_of = worker_settings_of
        self._on_event = on_event
        self._session_lock = session_lock
        self._memory_available_gb = memory_available_gb or _default_memory_gb
        self._on_work_changed = on_work_changed
        self._schema_ready = False
        self._loaded = False
        self._schema_lock = asyncio.Lock()
        self._locks: dict[str, asyncio.Lock] = {}
        self._groups: dict[str, GroupSummary] = {}
        self._session_to_group: dict[str, str] = {}
        self._starting: set[str] = set()
        self._anyway: set[str] = set()
        self._advancing: set[str] = set()
        self._advance_again: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._wired = False

    def _lock(self, group_id: str) -> asyncio.Lock:
        return self._locks.setdefault(group_id, asyncio.Lock())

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

    @property
    def is_loaded(self) -> bool:
        """Whether existing persisted groups have been loaded into cache."""
        return self._loaded

    def attach_keeper(self, keeper: WorkKeeper) -> None:
        """Hooks work decoration, `tell()`, broadcaster events, and lander cleanup checks once."""
        if self._wired:
            return
        self._wired = True
        keeper.lander.groups = self
        prior_work_for = keeper.work_for
        prior_tell = keeper.tell
        if self._on_work_changed is None:
            self._on_work_changed = prior_tell

        def _work_for_with_group(session: SessionSummary) -> Work:
            return self.attach_work_to(session.id, prior_work_for(session), session=session)

        def _tell_with_group(session_id: str) -> None:
            prior_tell(session_id)
            self.hear_work(session_id)

        keeper.work_for = _work_for_with_group  # type: ignore[method-assign]
        keeper.tell = _tell_with_group  # type: ignore[method-assign]
        prior_on_event = self._agent.broadcaster.on_event

        def _on_session_event(session_id: str, event: dict[str, Any]) -> None:
            prior_on_event(session_id, event)
            self.hear(session_id, event)

        self._agent.broadcaster.on_event = _on_session_event

    async def _reconcile_landing(self, group: _GroupRow) -> str | None:
        branch_tip = await git_work.tip_of(
            group.project, f"refs/heads/{group.integration_branch}"
        )
        target_tip = await git_work.tip_of(group.project, f"refs/heads/{group.target}")
        landed = False
        if branch_tip and target_tip:
            code, _, _ = await run(
                ["git", "merge-base", "--is-ancestor", branch_tip, target_tip],
                group.project,
            )
            landed = code == 0
        integration_copy = group.integration_copy
        if landed:
            group.state = "landed"
            group.error = None
            for part in group.parts:
                part.stage = "landed"
            group.integration_copy = None
        else:
            group.state = "failed"
            group.error = words.LANDING_INTERRUPTED
        group.updated_at = utc_now()
        try:
            values = await _project_values(group.project)
            _scrub_group(group, values)
        except Exception:
            group.line = without_secrets(_group_line(group))
        await self._replace_group(group)
        return integration_copy if landed else None

    async def start(self) -> None:
        await self._ensure_schema()
        reconciled_landed: list[GroupSummary] = []
        cleanup_copies: list[str] = []
        working_ids: list[str] = []
        for group in await self._load_all():
            if group.state == "landing":
                copy_to_remove = await self._reconcile_landing(group)
                model = group.to_model()
                self._cache(model)
                if copy_to_remove:
                    cleanup_copies.append(copy_to_remove)
                if model.state == "landed":
                    reconciled_landed.append(model)
                else:
                    self._notify_work(model)
            else:
                self._cache(group.to_model())
                if group.state == "working":
                    working_ids.append(group.id)
        self._loaded = True
        for copy_path in cleanup_copies:
            if Path(copy_path).is_dir():
                with suppress(GitProblem, OSError):
                    await git_work.remove_copy(copy_path, has_landed=True)
        for model in reconciled_landed:
            for part in model.parts:
                if part.session_id:
                    self._keeper.look_soon(part.session_id)
            self._notify_work(model)
        for group_id in working_ids:
            self._advance_later(group_id)

    async def close(self) -> None:
        tasks = list(self._tasks)
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def blocks_session(self, session_id: str) -> bool:
        """Whether this session belongs to a split plan that has not yet merged into its target."""
        group_id = self._session_to_group.get(session_id)
        if group_id is None:
            return False
        group = self._groups.get(group_id)
        return group is not None and group.state != "landed"

    def attach_work_to(
        self, session_id: str, work: Work, *, session: SessionSummary | None = None
    ) -> Work:
        """Attaches `work.group` and blocks `"in_main"` / `clean_up` until `group.state == "landed"`."""
        group_id = self._session_to_group.get(session_id)
        if group_id is None:
            return work
        group = self._groups.get(group_id)
        if group is None:
            return work
        pos = next((idx for idx, part in enumerate(group.parts) if part.session_id == session_id), None)
        if pos is None:
            return work
        part = group.parts[pos]
        by_id = {entry.id: entry for entry in group.parts}
        waits_for = next(
            (
                by_id[dep].title
                for dep in part.after
                if dep in by_id and by_id[dep].stage not in ("merged", "landed")
            ),
            None,
        )
        badge = WorkGroup(
            id=group.id,
            title=group.title,
            part=pos + 1,
            of=len(group.parts),
            waits_for=waits_for,
        )
        updates: dict[str, Any] = {"group": badge}
        if group.state != "landed":
            if work.main is not None and work.main.state == "in_main":
                updates["main"] = work.main.model_copy(update={"state": "open"})
            if work.why == "in_main":
                if group.state == "ready":
                    next_state: Literal["needs_you", "working", "ready", "done"] = "ready"
                    next_why = "checked"
                    next_step: WorkStep | None = WorkStep(
                        do="land_group", title=words.merge_into(group.target)
                    )
                elif group.state == "failed":
                    next_state = "needs_you"
                    next_why = "not_landed"
                    next_step = None
                else:
                    next_state = "working"
                    next_why = "waiting"
                    next_step = None
                next_line = line_of(words.group_part_waiting(group.target))
                updates.update(
                    {
                        "state": next_state,
                        "why": next_why,
                        "next": next_step,
                        "also": [],
                        "line": next_line,
                        "order": order_of(
                            next_state,
                            next_why,
                            session.updated_at if session is not None else utc_now(),
                        ),
                    }
                )
                candidate = work.model_copy(update=updates)
                if next_state not in ("needs_you", "ready"):
                    updates["event_id"] = None
                elif session is not None:
                    record = self._keeper.record_of(session_id) or WorkRecord()
                    updates["event_id"] = _event_id(session, record, candidate)
                else:
                    raw = f"{group.id}:{group.state}:{group.target}:{next_line}"
                    key = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
                    updates["event_id"] = f"work:{session_id}:{next_why}:{key}"
            else:
                blocked_dos = ("clean_up", "land")
                if work.next is not None and work.next.do in blocked_dos:
                    if work.next.do == "land" and group.state == "ready":
                        updates["next"] = WorkStep(
                            do="land_group", title=words.merge_into(group.target)
                        )
                    else:
                        updates["next"] = None
                if work.also and any(step.do in blocked_dos for step in work.also):
                    updates["also"] = [step for step in work.also if step.do not in blocked_dos]
        return work.model_copy(update=updates)

    def attach_work(self, session: SessionSummary) -> SessionSummary:
        """Attaches `work.group` from cached state without I/O."""
        if session.work is None:
            return session
        return session.model_copy(
            update={"work": self.attach_work_to(session.id, session.work, session=session)}
        )

    def hear_work(self, session_id: str) -> None:
        """Schedules advancement when a working part updates its work state."""
        group_id = self._session_to_group.get(session_id)
        if group_id is None:
            return
        if group_id in self._starting:
            self._advance_again.add(group_id)
            return
        group = self._groups.get(group_id)
        if group is None or group.state != "working":
            return
        if self._agent.is_running(session_id):
            return
        self._advance_later(group_id)

    def hear(self, session_id: str, event: dict[str, Any]) -> None:
        """Schedules advancement when a working part finishes or updates its work."""
        group_id = self._session_to_group.get(session_id)
        if group_id is None:
            return
        kind = event.get("type")
        if kind != "work_updated" and not (kind == "status" and event.get("state") == "idle"):
            return
        if group_id in self._starting:
            self._advance_again.add(group_id)
            return
        group = self._groups.get(group_id)
        if group is None or group.state != "working":
            return
        if not self._agent.is_running(session_id):
            self._advance_later(group_id)

    def _advance_later(self, group_id: str) -> None:
        if group_id in self._advancing:
            self._advance_again.add(group_id)
            return
        self._advancing.add(group_id)

        async def _run() -> None:
            try:
                while True:
                    self._advance_again.discard(group_id)
                    await self._advance(group_id)
                    if group_id not in self._advance_again:
                        break
            except GroupNotFound:
                return
            except Exception:
                logger.exception("Could not advance split plan %s", group_id)
            finally:
                self._advancing.discard(group_id)
                self._advance_again.discard(group_id)

        task = asyncio.create_task(_run(), name=f"hg-group-advance-{group_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _cache(self, group: GroupSummary) -> None:
        previous = self._groups.get(group.id)
        if previous is not None:
            for part in previous.parts:
                if part.session_id and self._session_to_group.get(part.session_id) == group.id:
                    self._session_to_group.pop(part.session_id, None)
        self._groups[group.id] = group
        for part in group.parts:
            if part.session_id:
                self._session_to_group[part.session_id] = group.id

    async def _emit(self, group: GroupSummary) -> None:
        if self._on_event is not None:
            await self._on_event(_event_payload(group))

    def _notify_work(self, group: GroupSummary) -> None:
        if self._on_work_changed is None:
            return
        for part in group.parts:
            if part.session_id:
                self._on_work_changed(part.session_id)

    async def _new_group_ids(self, project: str) -> tuple[str, str]:
        for length in (4, 6, 8, 12):
            for _ in range(10):
                short = uuid.uuid4().hex[:length]
                gid = f"grp-{short}"
                branch = f"hyg/group-{short}"
                if gid in self._groups:
                    continue
                if await git_work.tip_of(project, f"refs/heads/{branch}") is not None:
                    continue
                return gid, branch
        short = uuid.uuid4().hex[:12]
        return f"grp-{short}", f"hyg/group-{short}"

    async def _usable_local_models(self) -> list[str]:
        try:
            async with asyncio.timeout(2.0):
                online = await self._agent.lmstudio.is_online()
                if not online:
                    return []
                models = await self._agent.lmstudio.list_models()
        except Exception:
            return []
        usable = [
            m for m in models if m.state in ("loaded", "ready") and m.fit == "yes" and m.uses_tools
        ]
        return [LOCAL_AGENT] if usable else []

    async def _suggest_agent(
        self,
        *,
        title: str,
        prompt: str,
        touches: list[str],
        fallback_agent: str | None,
        ready_plans: list[str],
        local_ids: list[str],
        now: float,
    ) -> str:
        is_hard = len(touches) >= 3 or bool(_HARD_WORDS.search(f"{title} {prompt}"))
        pacer = getattr(self._agent.agents, "pacer", None)
        if pacer is not None and (ready_plans or local_ids):
            advice = pacer.advise(Piece(is_hard=is_hard), ready_plans, local_ids, now)
            if advice.worker is not None:
                return advice.worker
        if ready_plans:
            return ready_plans[0]
        if local_ids:
            return local_ids[0]
        return fallback_agent or LOCAL_AGENT

    async def _build_parts(
        self,
        group_id: str,
        raw_parts: list[DraftPartInput],
        *,
        infer_deps: bool,
        fallback_agent: str | None,
        values: Values,
    ) -> list[_PartRow]:
        settings = normalize_worker_settings(
            self._worker_settings_of() if self._worker_settings_of is not None else None
        )
        ready_raw = [info.id for info in self._agent.agents.infos() if info.state == "ready"]
        ready_plans = _ordered_plans(ready_raw, settings["fallback_order"])
        local_ids = await self._usable_local_models() if settings["suggest_local_when_low"] else []
        now = time.time()

        used_ids: set[str] = set()
        id_map: dict[str, str] = {}
        assigned_ids: list[str | None] = [None] * len(raw_parts)
        for idx, spec in enumerate(raw_parts):
            raw_id = spec.id.strip() if spec.id is not None else ""
            if not raw_id:
                continue
            _check_no_secret(raw_id, values)
            normalized = _normalize_part_id(raw_id)
            if raw_id in id_map or (normalized and normalized in used_ids):
                raise GroupConflict(words.GROUP_DUPLICATE_PART)
            if normalized:
                used_ids.add(normalized)
                id_map[raw_id] = normalized
                assigned_ids[idx] = normalized
        for idx, spec in enumerate(raw_parts):
            if assigned_ids[idx] is not None:
                continue
            pid = _clean_part_id(None, idx, used_ids)
            raw_id = spec.id.strip() if spec.id is not None else ""
            if raw_id:
                id_map[raw_id] = pid
            assigned_ids[idx] = pid

        parts: list[_PartRow] = []
        for idx, spec in enumerate(raw_parts):
            pid = assigned_ids[idx]
            assert pid is not None
            _check_no_secret(pid, values)
            if spec.model_id is not None:
                _check_no_secret(spec.model_id, values)
            prompt = (spec.prompt or spec.title).strip()
            touches = _clean_touches(spec.touches) if spec.touches else _infer_touches(spec.title, prompt)
            agent_id = spec.agent_id or await self._suggest_agent(
                title=spec.title,
                prompt=prompt,
                touches=touches,
                fallback_agent=fallback_agent,
                ready_plans=ready_plans,
                local_ids=local_ids,
                now=now,
            )
            model_id = (spec.model_id or "default").strip() or "default"
            if spec.after is not None:
                after: list[str] = []
                for raw_dep in spec.after:
                    dep = raw_dep.strip()
                    if not dep:
                        continue
                    _check_no_secret(dep, values)
                    resolved = id_map.get(dep, dep)
                    if resolved not in after:
                        after.append(resolved)
            elif infer_deps:
                ancestors = _ancestors_map(parts)
                overlapping = [
                    prior_part for prior_part in parts if _touches_overlap(touches, prior_part.touches)
                ]
                # Drop overlapping ancestors already transitively required by another overlapping prior part.
                covered: set[str] = set()
                for prior_part in overlapping:
                    covered.update(ancestors[prior_part.id])
                after = [prior_part.id for prior_part in overlapping if prior_part.id not in covered]
            else:
                after = []
            parts.append(
                _PartRow(
                    id=pid,
                    group_id=group_id,
                    position=idx,
                    session_id=None,
                    title=spec.title,
                    prompt=prompt,
                    agent_id=agent_id,
                    model_id=model_id,
                    branch_name=None,
                    copy_path=None,
                    touches=touches,
                    after=after,
                    stage="draft",
                )
            )
        _validate_dag(parts)
        return parts

    async def propose(
        self,
        body: ProposeGroupRequest,
        *,
        project: str | None = None,
        source_session: SessionSummary | None = None,
        save: bool = True,
    ) -> GroupSummary:
        await self._ensure_schema()
        raw_steps: list[DraftPartInput]
        if body.plan_steps is not None:
            raw_steps = list(body.plan_steps)
        elif source_session is not None:
            raw_steps = [DraftPartInput(title=step.title, status=step.status) for step in source_session.plan_steps]
        else:
            raise GroupConflict(words.GROUP_NEED_SOURCE)
        if len(raw_steps) < 2:
            raise GroupConflict(words.GROUP_NEEDS_STEPS)
        folder = project or body.project or (self._keeper.project_of(source_session) if source_session else None)
        if not folder:
            raise GroupConflict(words.GROUP_NEED_SOURCE)
        root = await ask(folder, "rev-parse", "--show-toplevel")
        if root is None:
            raise GroupConflict(words.GROUP_NEEDS_GIT)
        canonical = await git_work.project_of(root)
        target = (body.target or await git_work.current_branch(canonical) or "main").strip()
        if not _is_clean_target(target):
            raise GroupConflict(words.GROUP_BAD_TARGET)
        values = await _project_values(canonical)
        _check_no_secret(target, values)

        gid, integration_branch = await self._new_group_ids(canonical)
        fallback_agent = source_session.agent_id if source_session is not None else None
        parts = await self._build_parts(
            gid, raw_steps, infer_deps=True, fallback_agent=fallback_agent, values=values
        )
        group_title = (
            body.title.strip()
            if body.title and body.title.strip()
            else (source_session.title if source_session is not None else title_for(parts[0].title))
        )
        now = utc_now()
        row = _GroupRow(
            id=gid,
            project=canonical,
            title=group_title,
            target=target,
            integration_branch=integration_branch,
            integration_copy=None,
            base_commit=None,
            state="draft",
            line="",
            source_session_id=source_session.id if source_session is not None else body.session_id,
            agent_mode=body.agent_mode,
            sandbox_policy=body.sandbox_policy,
            reasoning_effort=body.reasoning_effort,
            error=None,
            created_at=now,
            updated_at=now,
            parts=parts,
        )
        _scrub_group(row, values)
        if not save:
            return row.to_model()
        await self._insert_group(row)
        model = row.to_model()
        self._cache(model)
        await self._emit(model)
        return model

    async def create(self, body: CreateGroupRequest, *, project: str | None = None) -> GroupSummary:
        await self._ensure_schema()
        folder = project or body.project
        root = await ask(folder, "rev-parse", "--show-toplevel")
        if root is None:
            raise GroupConflict(words.GROUP_NEEDS_GIT)
        canonical = await git_work.project_of(root)
        target = (body.target or await git_work.current_branch(canonical) or "main").strip()
        if not _is_clean_target(target):
            raise GroupConflict(words.GROUP_BAD_TARGET)
        values = await _project_values(canonical)
        _check_no_secret(target, values)
        if body.source_session_id is not None:
            _check_no_secret(body.source_session_id, values)
            if await self._db.get_session(body.source_session_id) is None:
                raise GroupConflict(words.GROUP_NEED_SOURCE)

        gid, integration_branch = await self._new_group_ids(canonical)
        parts = await self._build_parts(
            gid, body.parts, infer_deps=False, fallback_agent=None, values=values
        )
        now = utc_now()
        row = _GroupRow(
            id=gid,
            project=canonical,
            title=body.title,
            target=target,
            integration_branch=integration_branch,
            integration_copy=None,
            base_commit=None,
            state="draft",
            line="",
            source_session_id=body.source_session_id,
            agent_mode=body.agent_mode,
            sandbox_policy=body.sandbox_policy,
            reasoning_effort=body.reasoning_effort,
            error=None,
            created_at=now,
            updated_at=now,
            parts=parts,
        )
        _scrub_group(row, values)
        await self._insert_group(row)
        model = row.to_model()
        self._cache(model)
        await self._emit(model)
        return model

    async def list(self, *, project: str | None = None) -> list[GroupSummary]:
        await self._ensure_schema()
        canonical = os.path.realpath(project) if project else None
        rows = await self._load_all()
        summaries = []
        for row in rows:
            model = row.to_model()
            self._cache(model)
            if canonical is None or os.path.realpath(model.project) == canonical:
                summaries.append(model)
        return summaries

    async def get(self, group_id: str) -> GroupSummary:
        await self._ensure_schema()
        row = await self._load_group(group_id)
        if row is None:
            raise GroupNotFound(words.NO_SUCH_GROUP)
        model = row.to_model()
        self._cache(model)
        return model

    async def update(self, group_id: str, body: UpdateGroupRequest) -> GroupSummary:
        await self._ensure_schema()
        async with self._lock(group_id):
            row = await self._load_group(group_id)
            if row is None:
                raise GroupNotFound(words.NO_SUCH_GROUP)
            if row.state != "draft":
                raise GroupConflict(words.GROUP_ALREADY_STARTED)
            values = await _project_values(row.project)
            if body.title is not None:
                row.title = body.title
            if body.target is not None:
                target = body.target.strip()
                if not _is_clean_target(target):
                    raise GroupConflict(words.GROUP_BAD_TARGET)
                _check_no_secret(target, values)
                row.target = target
            if body.agent_mode is not None:
                row.agent_mode = body.agent_mode
            if body.sandbox_policy is not None:
                row.sandbox_policy = body.sandbox_policy
            if body.reasoning_effort is not None:
                row.reasoning_effort = body.reasoning_effort
            if body.parts is not None:
                row.parts = await self._build_parts(
                    group_id, body.parts, infer_deps=False, fallback_agent=None, values=values
                )
            row.updated_at = utc_now()
            _scrub_group(row, values)
            await self._replace_group(row)
            model = row.to_model()
            self._cache(model)
        await self._emit(model)
        return model

    async def _validate_agents(self, parts: list[_PartRow]) -> None:
        infos = {info.id: info for info in self._agent.agents.infos()}
        needs_settle = False
        for part in parts:
            if part.agent_id == LOCAL_AGENT:
                continue
            if part.agent_id not in infos:
                if not await self._agent.agents.knows(part.agent_id):
                    raise GroupConflict(words.AGENT_NOT_AVAILABLE)
                infos = {info.id: info for info in self._agent.agents.infos()}
            info = infos.get(part.agent_id)
            if info is not None and info.state == "checking":
                needs_settle = True
        if needs_settle:
            infos = {info.id: info for info in await self._agent.agents.settled()}
        for part in parts:
            if part.agent_id == LOCAL_AGENT:
                if not await self._agent.lmstudio.is_online():
                    raise GroupConflict(words.GROUP_NO_LOCAL_ENGINE)
                continue
            info = infos.get(part.agent_id)
            if info is None:
                raise GroupConflict(words.AGENT_NOT_AVAILABLE)
            if info.state != "ready":
                raise GroupConflict(info.detail or words.group_agent_not_ready(info.name))

    def _unique_copy_id(self, project: str, used_prefixes: set[str]) -> str:
        prefix_base = Path(project).name
        copies = git_work.copies_folder()
        for _ in range(100):
            sid = str(uuid.uuid4())
            short = sid.replace("-", "")[:6]
            if short in used_prefixes:
                continue
            if (copies / f"{prefix_base}-{short}").exists():
                continue
            used_prefixes.add(short)
            return sid
        sid = str(uuid.uuid4())
        used_prefixes.add(sid.replace("-", "")[:6])
        return sid

    async def _start_one_part(
        self,
        group: _GroupRow,
        part: _PartRow,
        *,
        base_commit: str,
        used_prefixes: set[str],
        used_branches: set[str],
        values: Values,
    ) -> tuple[str, str]:
        sid = self._unique_copy_id(group.project, used_prefixes)
        part_branch = _part_branch_name(group.integration_branch, part.id, part.position, used_branches)
        while await git_work.tip_of(group.project, f"refs/heads/{part_branch}") is not None:
            part_branch = _part_branch_name(group.integration_branch, f"{part.id}-{uuid.uuid4().hex[:3]}", part.position, used_branches)
        copy_path = await git_work.make_copy(
            group.project,
            sid,
            base_commit=base_commit,
            branch_name=part_branch,
        )
        session_created = False
        try:
            await bring_keys(group.project, copy_path)
            model_id = (
                await self._default_model_of(LOCAL_AGENT)
                if part.agent_id == LOCAL_AGENT and part.model_id == "default"
                else part.model_id
            )
            title = title_for(without_secrets(_scrub(f"{group.title}: {part.title}", values)))
            session = await self._db.create_session(
                session_id=sid,
                title=title,
                workspace_path=copy_path,
                copy_of=group.project,
                agent_id=part.agent_id,
                model_id=model_id,
                reasoning_effort=group.reasoning_effort,
                agent_mode=group.agent_mode,
                sandbox_policy=group.sandbox_policy,
            )
            session_created = True
            self._agent.without_apps(sid)
            await self._keeper.created(session)
            record = self._keeper.record_of(sid)
            if record is not None:
                record.target = group.target
                await self._keeper.save(sid)
            await self._agent.nets.begin(sid, copy_path, group.project)
            part.session_id = sid
            part.model_id = model_id
            part.branch_name = part_branch
            part.copy_path = copy_path
            part.stage = "working"
            return sid, copy_path
        except BaseException:
            if session_created:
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
                await git_work.forget_snapshots(group.project, sid)
            raise

    async def start_group(self, group_id: str) -> GroupSummary:
        await self._ensure_schema()
        row = await self._load_group(group_id)
        if row is not None and row.state == "working" and _held_for_memory(row.parts):
            # The person says to start them anyway.
            self._anyway.add(group_id)
            await self._advance(group_id)
            return await self.get(group_id)
        saved_working = False
        self._starting.add(group_id)
        try:
            async with self._lock(group_id):
                row = await self._load_group(group_id)
                if row is None:
                    raise GroupNotFound(words.NO_SUCH_GROUP)
                if row.state != "draft":
                    raise GroupConflict(words.GROUP_ALREADY_STARTED)
                _validate_dag(row.parts)
                root = await ask(row.project, "rev-parse", "--show-toplevel")
                if root is None:
                    raise GroupConflict(words.GROUP_NEEDS_GIT)
                row.project = await git_work.project_of(root)
                values = await _project_values(row.project)
                _check_no_secret(row.target, values)
                for part in row.parts:
                    _check_no_secret(part.id, values)
                base_commit = await git_work.tip_of(row.project, f"refs/heads/{row.target}")
                if base_commit is None:
                    raise GroupConflict(words.GROUP_BAD_TARGET)
                await self._validate_agents(row.parts)

                used_prefixes: set[str] = set()
                used_branches: set[str] = {row.integration_branch}
                integration_id = self._unique_copy_id(row.project, used_prefixes)
                integration_copy: str | None = None
                started_copies: list[tuple[str, str]] = []
                previous_parts = [
                    (part.id, part.session_id, part.branch_name, part.copy_path, part.model_id, part.stage)
                    for part in row.parts
                ]
                try:
                    integration_copy = await git_work.make_copy(
                        row.project,
                        integration_id,
                        base_commit=base_commit,
                        branch_name=row.integration_branch,
                    )
                    row.integration_copy = integration_copy
                    row.base_commit = base_commit
                    for part in row.parts:
                        part.stage = "waiting"
                    ready_parts = [part for part in row.parts if not part.after]
                    low = await asyncio.to_thread(self._memory_available_gb) < _LOW_MEMORY_GB
                    to_start = _fit_now(ready_parts, row.parts, low)
                    for part in to_start:
                        sid, copy_path = await self._start_one_part(
                            row,
                            part,
                            base_commit=base_commit,
                            used_prefixes=used_prefixes,
                            used_branches=used_branches,
                            values=values,
                        )
                        started_copies.append((sid, copy_path))
                    row.state = "working"
                    row.error = None
                    row.updated_at = utc_now()
                    _scrub_group(row, values)
                    await self._replace_group(row)
                    saved_working = True
                    model = row.to_model()
                    self._cache(model)
                    for part in to_start:
                        assert part.session_id is not None
                        await self._agent.handle_user_message(part.session_id, part.prompt)
                except BaseException as exc:
                    if saved_working:
                        saved_working = False
                        row.state = "draft"
                        row.integration_copy = None
                        row.base_commit = None
                        row.error = None
                        for part, prev in zip(row.parts, previous_parts, strict=True):
                            _, part.session_id, part.branch_name, part.copy_path, part.model_id, part.stage = prev
                        _scrub_group(row, values)
                        with suppress(Exception):
                            await self._replace_group(row)
                            self._cache(row.to_model())
                    for sid, copy_path in reversed(started_copies):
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
                            await git_work.forget_snapshots(row.project, sid)
                    if integration_copy is not None:
                        with suppress(GitProblem, OSError):
                            await git_work.remove_copy(integration_copy, has_landed=True)
                    if isinstance(exc, GitProblem):
                        raise GroupConflict(str(exc)) from exc
                    raise
        finally:
            self._starting.discard(group_id)
            pending_advance = group_id in self._advance_again
            self._advance_again.discard(group_id)
            if saved_working and pending_advance:
                self._advance_later(group_id)
        self._notify_work(model)
        await self._emit(model)
        return model

    async def _merge_part_into_group(self, group: _GroupRow, part: _PartRow, values: Values) -> str | None:
        if not part.copy_path or not part.branch_name or not Path(part.copy_path).is_dir():
            return _scrub(words.COULD_NOT_LOOK, values)
        record = self._keeper.record_of(part.session_id) if part.session_id else None
        if record is not None:
            excluded = {path: list(ids) for path, ids in record.excluded_parts.items() if ids}
            if excluded:
                total = sum(len(ids) for ids in excluded.values())
                return _scrub(words.group_excluded(total, list(excluded)), values)
        for _ in range(_MERGE_TRIES):
            try:
                status = await ask(part.copy_path, "status", "--porcelain")
                if status:
                    await git_work.commit(part.copy_path, _scrub(part.title, values))
            except git_work.NothingToCommit:
                pass
            except GitProblem as exc:
                return _scrub(str(exc), values)
            integration_tip = await git_work.tip_of(group.project, f"refs/heads/{group.integration_branch}")
            part_tip = await git_work.tip_of(part.copy_path, "HEAD")
            if not integration_tip or not part_tip:
                return _scrub(words.COULD_NOT_LOOK, values)
            anc_code, _, _ = await run(
                ["git", "merge-base", "--is-ancestor", part_tip, integration_tip],
                part.copy_path,
            )
            if anc_code == 0:
                return None
            try:
                await self._keeper.lander._run_branch_guard(
                    part.copy_path, integration_tip, part_tip, task=part.title
                )
                await git_work.refuse_keys_in(part.copy_path, integration_tip, part_tip)
                await git_merge.put_into(
                    part.copy_path, group.integration_branch, integration_tip, part_tip
                )
                return None
            except git_merge.Moved:
                continue
            except git_merge.Clash as exc:
                return _scrub(words.group_clash_with(part.title, exc.files), values)
            except GitProblem as exc:
                return _scrub(str(exc), values)
        return _scrub(words.kept_moving(group.integration_branch), values)

    async def _advance(self, group_id: str) -> None:
        changed = False
        started_prompts: list[tuple[str, str]] = []
        async with self._lock(group_id):
            if group_id in self._starting:
                return
            row = await self._load_group(group_id)
            if row is None:
                raise GroupNotFound(words.NO_SUCH_GROUP)
            if row.state != "working":
                return
            values = await _project_values(row.project)
            for part in row.parts:
                if part.stage != "working":
                    continue
                if not part.session_id:
                    part.stage = "failed"
                    changed = True
                    continue
                session = await self._db.get_session(part.session_id)
                if session is None or self._keeper.is_paused(part.session_id):
                    part.stage = "failed"
                    changed = True
                    continue
                live = self._keeper.live(part.session_id)
                if self._agent.is_running(part.session_id) or live.checking is not None or live.landing is not None:
                    continue
                if session.last_run is None:
                    continue
                work = self._keeper.work_for(self._agent.with_status(session))
                if work.checks is not None and work.checks.state in ("looking", "waiting", "running"):
                    continue
                if work.why in ("approval", "question", "secret"):
                    continue
                if (
                    session.last_run.outcome in _BAD_OUTCOMES
                    or (work.checks is not None and work.checks.state == "failed")
                    or (work.state == "needs_you" and work.why in _TERMINAL_NEEDS_YOU)
                ):
                    part.stage = "failed"
                    if work.why in ("tests_bent", "checks_failed") or (
                        work.checks is not None and work.checks.state == "failed"
                    ):
                        row.error = _scrub(work.line, values)
                    changed = True
                    continue
                problem = await self._merge_part_into_group(row, part, values)
                if problem is not None:
                    part.stage = "failed"
                    row.error = problem
                else:
                    part.stage = "merged"
                changed = True

            merged_ids = {part.id for part in row.parts if part.stage == "merged"}
            eligible = [
                part
                for part in row.parts
                if part.stage == "waiting" and all(dep in merged_ids for dep in part.after)
            ]
            if eligible:
                low = group_id not in self._anyway and await asyncio.to_thread(self._memory_available_gb) < _LOW_MEMORY_GB
                to_start = _fit_now(eligible, row.parts, low)
                if to_start:
                    integration_tip = await git_work.tip_of(
                        row.project, f"refs/heads/{row.integration_branch}"
                    )
                    if integration_tip is not None:
                        used_prefixes = {
                            Path(p.copy_path).name.rsplit("-", 1)[-1]
                            for p in row.parts
                            if p.copy_path
                        }
                        if row.integration_copy:
                            used_prefixes.add(Path(row.integration_copy).name.rsplit("-", 1)[-1])
                        used_branches = {row.integration_branch} | {
                            p.branch_name for p in row.parts if p.branch_name
                        }
                        for part in to_start:
                            try:
                                sid, _ = await self._start_one_part(
                                    row,
                                    part,
                                    base_commit=integration_tip,
                                    used_prefixes=used_prefixes,
                                    used_branches=used_branches,
                                    values=values,
                                )
                                started_prompts.append((sid, part.prompt))
                            except Exception as exc:
                                part.stage = "failed"
                                row.error = _scrub(str(exc), values)
                            changed = True

            prev_state, prev_line = row.state, row.line
            if all(part.stage == "merged" for part in row.parts):
                row.state = "ready"
            elif any(part.stage == "working" for part in row.parts):
                row.state = "working"
            elif any(part.stage == "failed" for part in row.parts):
                row.state = "failed"
            else:
                row.state = "failed"
            _scrub_group(row, values)
            if row.state != prev_state or row.line != prev_line:
                changed = True
            if changed:
                row.updated_at = utc_now()
                await self._replace_group(row)
            model = row.to_model()
            self._cache(model)
            for sid, prompt in started_prompts:
                try:
                    await self._agent.handle_user_message(sid, prompt)
                except Exception as exc:
                    failed_part = next((p for p in row.parts if p.session_id == sid), None)
                    if failed_part is not None:
                        failed_part.stage = "failed"
                    row.error = _scrub(str(exc), values)
                    if all(p.stage == "merged" for p in row.parts):
                        row.state = "ready"
                    elif any(p.stage == "working" for p in row.parts):
                        row.state = "working"
                    else:
                        row.state = "failed"
                    _scrub_group(row, values)
                    row.updated_at = utc_now()
                    await self._replace_group(row)
                    model = row.to_model()
                    self._cache(model)
        if changed:
            self._notify_work(model)
            await self._emit(model)

    async def land(self, group_id: str, *, reviewed: list[str] | None = None) -> GroupSummary:
        await self._ensure_schema()
        async with self._lock(group_id):
            row = await self._load_group(group_id)
            if row is None:
                raise GroupNotFound(words.NO_SUCH_GROUP)
            if row.state == "draft":
                raise GroupConflict(words.GROUP_NOT_STARTED)
            if row.state == "landed":
                raise GroupConflict(words.GROUP_ALREADY_LANDED)
            all_merged = bool(row.parts) and all(part.stage == "merged" for part in row.parts)
            if row.state != "ready" and not (row.state == "failed" and all_merged):
                raise GroupConflict(words.GROUP_NOT_READY)

            values = await _project_values(row.project)
            row.state = "landing"
            row.error = None
            row.updated_at = utc_now()
            _scrub_group(row, values)
            await self._replace_group(row)
            landing_model = row.to_model()
            self._cache(landing_model)
            await self._emit(landing_model)

            try:
                await self._keeper.lander.land_branch(
                    row.project,
                    row.integration_branch,
                    row.target,
                    work_dir=row.integration_copy,
                    sandbox_policy=row.sandbox_policy,
                    task=row.title, reviewed=reviewed, scrub=lambda text: _scrub(text, values),
                )
            except BaseException as exc:
                fresh_values = values
                if isinstance(exc, Exception):
                    try:
                        fresh_values = await _project_values(row.project)
                    except Exception:
                        fresh_values = values
                row.state = "failed"
                row.error = (
                    _scrub(str(exc), fresh_values)
                    if isinstance(exc, Exception)
                    else None
                )
                row.updated_at = utc_now()
                _scrub_group(row, fresh_values)
                with suppress(Exception):
                    await self._replace_group(row)
                failed_model = row.to_model()
                self._cache(failed_model)
                self._notify_work(failed_model)
                with suppress(Exception):
                    await self._emit(failed_model)
                if isinstance(exc, GitProblem):
                    raise GroupConflict(row.error or without_secrets(str(exc))) from exc
                raise

            integration_copy = row.integration_copy
            row.state = "landed"
            row.error = None
            for part in row.parts:
                part.stage = "landed"
            row.integration_copy = None
            row.updated_at = utc_now()
            _scrub_group(row, values)
            await self._replace_group(row)
            landed_model = row.to_model()
            self._cache(landed_model)
        if integration_copy and Path(integration_copy).is_dir():
            with suppress(GitProblem, OSError):
                await git_work.remove_copy(integration_copy, has_landed=True)
        for part in landed_model.parts:
            if part.session_id:
                self._keeper.look_soon(part.session_id)
        self._notify_work(landed_model)
        await self._emit(landed_model)
        return landed_model

    async def _insert_group(self, group: _GroupRow) -> None:
        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute(
                        """
                        INSERT INTO plan_groups (
                            id, project, title, target, integration_branch, integration_copy,
                            base_commit, state, line, source_session_id, agent_mode,
                            sandbox_policy, reasoning_effort, error, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            group.id,
                            group.project,
                            group.title,
                            group.target,
                            group.integration_branch,
                            group.integration_copy,
                            group.base_commit,
                            group.state,
                            group.line,
                            group.source_session_id,
                            group.agent_mode,
                            group.sandbox_policy,
                            group.reasoning_effort,
                            group.error,
                            group.created_at,
                            group.updated_at,
                        ),
                    )
                    await self._write_parts(conn, group)
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._db._run_write(_op)

    async def _replace_group(self, group: _GroupRow) -> None:
        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await conn.execute(
                        """
                        UPDATE plan_groups
                        SET project = ?, title = ?, target = ?, integration_branch = ?,
                            integration_copy = ?, base_commit = ?, state = ?, line = ?,
                            source_session_id = ?, agent_mode = ?, sandbox_policy = ?,
                            reasoning_effort = ?, error = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            group.project,
                            group.title,
                            group.target,
                            group.integration_branch,
                            group.integration_copy,
                            group.base_commit,
                            group.state,
                            group.line,
                            group.source_session_id,
                            group.agent_mode,
                            group.sandbox_policy,
                            group.reasoning_effort,
                            group.error,
                            group.updated_at,
                            group.id,
                        ),
                    )
                    await conn.execute("DELETE FROM plan_parts WHERE group_id = ?", (group.id,))
                    await self._write_parts(conn, group)
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._db._run_write(_op)

    @staticmethod
    async def _write_parts(conn: aiosqlite.Connection, group: _GroupRow) -> None:
        for idx, part in enumerate(group.parts):
            await conn.execute(
                """
                INSERT INTO plan_parts (
                    id, group_id, position, session_id, title, prompt, agent_id, model_id,
                    branch_name, copy_path, touches_json, after_json, stage
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    part.id,
                    group.id,
                    idx,
                    part.session_id,
                    part.title,
                    part.prompt,
                    part.agent_id,
                    part.model_id,
                    part.branch_name,
                    part.copy_path,
                    json.dumps(part.touches),
                    json.dumps(part.after),
                    part.stage,
                ),
            )

    async def _load_group(self, group_id: str) -> _GroupRow | None:
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute("SELECT * FROM plan_groups WHERE id = ?", (group_id,)) as cur:
                row = await cur.fetchone()
            if row is None:
                return None
            async with conn.execute(
                "SELECT * FROM plan_parts WHERE group_id = ? ORDER BY position ASC",
                (group_id,),
            ) as cur:
                parts = [_row_to_part(part) for part in await cur.fetchall()]
        return _GroupRow(
            id=str(row["id"]),
            project=str(row["project"]),
            title=str(row["title"]),
            target=str(row["target"]),
            integration_branch=str(row["integration_branch"]),
            integration_copy=row["integration_copy"],
            base_commit=row["base_commit"],
            state=row["state"],
            line=str(row["line"]),
            source_session_id=row["source_session_id"],
            agent_mode=row["agent_mode"],
            sandbox_policy=row["sandbox_policy"],
            reasoning_effort=row["reasoning_effort"],
            error=row["error"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            parts=parts,
        )

    async def _load_all(self) -> list[_GroupRow]:
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            async with conn.execute("SELECT * FROM plan_groups ORDER BY created_at ASC") as cur:
                group_rows = await cur.fetchall()
            async with conn.execute(
                "SELECT * FROM plan_parts ORDER BY group_id ASC, position ASC"
            ) as cur:
                by_group: dict[str, list[_PartRow]] = {}
                for part_row in await cur.fetchall():
                    part = _row_to_part(part_row)
                    by_group.setdefault(part.group_id, []).append(part)
        return [
            _GroupRow(
                id=str(row["id"]),
                project=str(row["project"]),
                title=str(row["title"]),
                target=str(row["target"]),
                integration_branch=str(row["integration_branch"]),
                integration_copy=row["integration_copy"],
                base_commit=row["base_commit"],
                state=row["state"],
                line=str(row["line"]),
                source_session_id=row["source_session_id"],
                agent_mode=row["agent_mode"],
                sandbox_policy=row["sandbox_policy"],
                reasoning_effort=row["reasoning_effort"],
                error=row["error"],
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
                parts=by_group.get(str(row["id"]), []),
            )
            for row in group_rows
        ]
