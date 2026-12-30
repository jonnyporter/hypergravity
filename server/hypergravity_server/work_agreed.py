"""What was agreed for a piece of work, and what was tried and failed.

Stored in `WorkRecord` (`session_work`) so there is one source across checks,
review, and handing over. Every save loads fresh secret values from disk and
merges them with the session net so values from `.env` never reach the database
even after a restart or rotation.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import stat
import time
import unicodedata
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import BaseModel, Field, field_validator

from . import words
from .db import utc_now
from .files import text as texts
from .files.hiding import COULD_HOLD_KEYS, Values, looks_secret
from .files.where import LARGEST, _MOST_WALKED, _WALKS, files_with_keys, listed, walk
from .git_run import ask
from .git_work import TOOL_FOLDERS, current_branch, project_of
from .models import SessionSummary
from .platform import is_elsewhere
from .projects import ChosenCheck, Projects
from .work import FAILED_TRIES_LIMIT, Agreed, FailedTry, WorkRecord
from .work_checks import CheckProblem, WrittenCheck

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

_MOST_FOLDERS = 40
_MOST_SECRET_FILES = 200
MAX_AGREED_ITEM_LENGTH = 500
AgreedItem = Annotated[str, Field(max_length=MAX_AGREED_ITEM_LENGTH)]


def _identity(text: str) -> str:
    return text


class AgreedAnswer(Agreed):
    """Agreed state paired with the recorded failed tries."""

    failed_tries: list[FailedTry] = Field(default_factory=list)


class AgreedPatch(BaseModel):
    """Requested edit to the agreed state. `revision` is required."""

    revision: int = Field(ge=0)
    goal: str | None = Field(default=None, max_length=2000)
    decisions: list[AgreedItem] | None = Field(default=None, max_length=100)
    boundaries: list[AgreedItem] | None = Field(default=None, max_length=100)
    checks: list[str | WrittenCheck] | None = Field(default=None, max_length=50)
    clear_failed_try_id: str | None = Field(default=None, max_length=100)

    @field_validator("revision", mode="before")
    @classmethod
    def _reject_bool_revision(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("revision must be an integer")
        return value


class AgreedConflict(RuntimeError):
    """The saved revision does not match the revision the caller edited."""

    def __init__(self, current: AgreedAnswer) -> None:
        super().__init__("Agreed revision conflict")
        self.current = current


class AgreedMissing(RuntimeError):
    """The session was deleted before the agreed state could be updated."""


class WorkAgreed:
    def __init__(self, agent: AgentRunner, projects: Projects, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._projects = projects
        self._keeper = keeper
        # Refcounted locks drop idle and deleted session entries automatically.
        self._locks: dict[str, list[Any]] = {}

    @asynccontextmanager
    async def _session_lock(self, session_id: str) -> AsyncIterator[None]:
        entry = self._locks.get(session_id)
        if entry is None:
            entry = [asyncio.Lock(), 0]
            self._locks[session_id] = entry
        entry[1] += 1
        try:
            async with entry[0]:
                yield
        finally:
            entry[1] -= 1
            if entry[1] == 0 and self._locks.get(session_id) is entry:
                del self._locks[session_id]

    async def get(self, session: SessionSummary) -> AgreedAnswer:
        async with self._session_lock(session.id):
            record = self._keeper.record_of(session.id)
            project = self._keeper.project_of(session)
            has_checks = bool(self._projects.of(project).checks)
            has_text = record is not None and (
                (
                    record.agreed is not None
                    and bool(
                        record.agreed.goal
                        or record.agreed.decisions
                        or record.agreed.boundaries
                        or record.agreed.checks
                    )
                )
                or bool(record.failed_tries)
            )
            if has_checks or has_text:
                scrub = await self._scrubber(session)
                if await self._agent.db.get_session(session.id) is None:
                    raise AgreedMissing()
                record = self._keeper.record_of(session.id)
            else:
                scrub = _identity
            return self._answer_with_scrub(session, record, scrub)

    async def patch(self, session: SessionSummary, wanted: AgreedPatch) -> AgreedAnswer:
        async with self._session_lock(session.id):
            await self._ensure_record(session)
            # Load secret scrubbers before touching project checks so failures leave state intact.
            scrub = await self._scrubber(session)
            record = self._live_record(session.id)
            current = record.agreed or Agreed()
            if wanted.revision != current.revision:
                raise AgreedConflict(self._answer_with_scrub(session, record, scrub))
            project = self._keeper.project_of(session)
            chosen: list[ChosenCheck] | None = None
            if wanted.checks is not None:
                prepared = await self._prepare_checks(project, session.workspace_path, wanted.checks, scrub)
                record = self._live_record(session.id)
                current = record.agreed or Agreed()
                if wanted.revision != current.revision:
                    raise AgreedConflict(self._answer_with_scrub(session, record, scrub))
                if await self._agent.db.get_session(session.id) is None:
                    raise AgreedMissing()
                chosen = await self._keeper.checker.resolve_in(
                    project, session.workspace_path, prepared, scrub_name=scrub
                )
                check_names = [scrub(check.name) for check in chosen]
            else:
                check_names = [scrub(check.name) for check in self._projects.of(project).checks]
            record = self._live_record(session.id)
            current = record.agreed or Agreed()
            if wanted.revision != current.revision:
                raise AgreedConflict(self._answer_with_scrub(session, record, scrub))
            if await self._agent.db.get_session(session.id) is None:
                raise AgreedMissing()
            prev_agreed, prev_tries = record.agreed, record.failed_tries
            goal = scrub(wanted.goal.strip()) if wanted.goal is not None else scrub(current.goal)
            decisions = (
                [scrub(item.strip()) for item in wanted.decisions if item.strip()]
                if wanted.decisions is not None
                else [scrub(item) for item in current.decisions]
            )
            boundaries = (
                [scrub(item.strip()) for item in wanted.boundaries if item.strip()]
                if wanted.boundaries is not None
                else [scrub(item) for item in current.boundaries]
            )
            tries = [
                _scrub_try(item, scrub)
                for item in record.failed_tries
                if wanted.clear_failed_try_id is None or item.id != wanted.clear_failed_try_id
            ][-FAILED_TRIES_LIMIT:]
            next_agreed = Agreed(
                goal=goal,
                decisions=decisions,
                boundaries=boundaries,
                checks=check_names,
                revision=current.revision + 1,
                updated_at=utc_now(),
            )
            candidate = record.model_copy(update={"agreed": next_agreed, "failed_tries": tries})
            await self._save_record(session.id, candidate)
            if chosen is not None:
                try:
                    await self._projects.change(project, checks=[check.model_dump() for check in chosen])
                except asyncio.CancelledError:
                    await self._reconcile_cancelled_checks(
                        session.id, project, record, prev_agreed, prev_tries, next_agreed, tries, chosen
                    )
                    raise
                except BaseException as exc:
                    if isinstance(exc, Exception):
                        try:
                            await self._rollback_record(session.id, record, prev_agreed, prev_tries)
                        except Exception:
                            pass
                    raise
            record.agreed = next_agreed
            record.failed_tries = tries
            if chosen is not None:
                self._keeper.tell_project(project)
            self._keeper.tell(session.id)
            return self._answer_with_scrub(session, record, scrub)

    async def record_failed_try(
        self,
        session: SessionSummary,
        *,
        summary: str,
        reason: str = "",
        files: list[str] | None = None,
        kind: str = "",
        agent_id: str | None = None,
        entry_id: str | None = None,
        at: str | None = None,
    ) -> FailedTry:
        async with self._session_lock(session.id):
            await self._ensure_record(session)
            scrub = await self._scrubber(session)
            record = self._live_record(session.id)
            if await self._agent.db.get_session(session.id) is None:
                raise AgreedMissing()
            entry = FailedTry(
                id=entry_id or uuid.uuid4().hex[:12],
                at=at or utc_now(),
                agent_id=scrub(agent_id if agent_id is not None else session.agent_id),
                summary=scrub(summary),
                reason=scrub(reason),
                files=[scrub(path) for path in (files or [])],
                kind=scrub(kind),
            )
            next_agreed = _scrub_agreed(record.agreed, scrub) if record.agreed is not None else None
            next_tries = [
                *(_scrub_try(item, scrub) for item in record.failed_tries),
                entry,
            ][-FAILED_TRIES_LIMIT:]
            candidate = record.model_copy(update={"agreed": next_agreed, "failed_tries": next_tries})
            await self._save_record(session.id, candidate)
            record.agreed = next_agreed
            record.failed_tries = next_tries
            self._keeper.tell(session.id)
            return entry

    async def _save_record(self, session_id: str, record: WorkRecord) -> None:
        if self._keeper.record_of(session_id) is None:
            raise AgreedMissing()
        async with self._keeper.live(session_id).saving:
            try:
                await self._agent.db.save_work(
                    session_id, record.model_dump_json(exclude_defaults=True)
                )
            except sqlite3.IntegrityError as exc:
                raise AgreedMissing() from exc

    async def _rollback_record(
        self,
        session_id: str,
        record: WorkRecord,
        prev_agreed: Agreed | None,
        prev_tries: list[FailedTry],
    ) -> None:
        if self._keeper.record_of(session_id) is None:
            return
        restored = record.model_copy(update={"agreed": prev_agreed, "failed_tries": prev_tries})
        async with self._keeper.live(session_id).saving:
            try:
                await self._agent.db.save_work(
                    session_id, restored.model_dump_json(exclude_defaults=True)
                )
            except sqlite3.IntegrityError:
                return

    async def _reconcile_cancelled_checks(
        self,
        session_id: str,
        project: str,
        record: WorkRecord,
        prev_agreed: Agreed | None,
        prev_tries: list[FailedTry],
        next_agreed: Agreed,
        next_tries: list[FailedTry],
        chosen: list[ChosenCheck],
    ) -> None:
        # Finish reconciliation even if the caller cancels again while waiting on SQLite.
        async def reconcile() -> None:
            try:
                persisted = await self._projects.reload(project)
                if persisted.checks == chosen:
                    record.agreed = next_agreed
                    record.failed_tries = next_tries
                    self._keeper.tell_project(project)
                    self._keeper.tell(session_id)
                else:
                    await self._rollback_record(session_id, record, prev_agreed, prev_tries)
            except Exception:
                pass

        task = asyncio.create_task(reconcile())
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if task.done():
                    break

    async def _prepare_checks(
        self,
        project: str,
        folder: str,
        wanted: list[str | WrittenCheck],
        scrub: Callable[[str], str],
    ) -> list[str | WrittenCheck]:
        needs_lookup = any(isinstance(entry, str) for entry in wanted)
        listed = (await self._keeper.checker.listed_in(project, folder)).checks if needs_lookup else []
        by_id = {check.id for check in listed}
        by_name: dict[str, list[str]] = {}
        by_scrubbed: dict[str, list[str]] = {}
        for check in listed:
            by_name.setdefault(check.name, []).append(check.id)
            by_scrubbed.setdefault(scrub(check.name), []).append(check.id)
        prepared: list[str | WrittenCheck] = []
        for entry in wanted:
            if isinstance(entry, WrittenCheck):
                if scrub(entry.command) != entry.command or scrub(entry.folder) != entry.folder:
                    raise CheckProblem(words.CHECK_HAS_SECRET)
                clean_name: str | None = scrub(entry.name)[:80] if entry.name else entry.name
                prepared.append(entry.model_copy(update={"name": clean_name}))
            elif entry in by_id:
                prepared.append(entry)
            else:
                matches = list(dict.fromkeys((*by_name.get(entry, ()), *by_scrubbed.get(entry, ()))))
                if len(matches) == 1:
                    prepared.append(matches[0])
                elif len(matches) > 1:
                    raise CheckProblem(words.names_many_checks(scrub(entry)))
                else:
                    raise CheckProblem(words.NO_SUCH_CHECK)
        return prepared

    def _answer_with_scrub(
        self, session: SessionSummary, record: WorkRecord | None, scrub: Callable[[str], str]
    ) -> AgreedAnswer:
        project = self._keeper.project_of(session)
        checks = [scrub(check.name) for check in self._projects.of(project).checks]
        agreed = record.agreed if record is not None and record.agreed is not None else Agreed()
        scrubbed_agreed = _scrub_agreed(agreed, scrub)
        tries = [_scrub_try(item, scrub) for item in record.failed_tries] if record is not None else []
        return AgreedAnswer(
            **scrubbed_agreed.model_dump(exclude={"checks"}),
            checks=checks,
            failed_tries=tries,
        )

    async def _ensure_record(self, session: SessionSummary) -> WorkRecord:
        record = self._keeper.record_of(session.id)
        if record is not None:
            return record
        if await self._agent.db.get_session(session.id) is None:
            raise AgreedMissing()
        # Resolve project metadata without calling keeper.created so a concurrent
        # before_message record with start/root/touched is never overwritten.
        project = await project_of(session.copy_of or session.workspace_path)
        target = await current_branch(session.copy_of) if session.copy_of and session.is_in_copy else None
        if await self._agent.db.get_session(session.id) is None:
            raise AgreedMissing()
        existing = self._keeper.record_of(session.id)
        if existing is not None:
            return existing
        record = WorkRecord(folder=session.workspace_path, is_copy=session.is_in_copy, project=project, target=target)
        self._keeper.records[session.id] = record
        live = self._keeper.live(session.id)
        live.folder, live.title = record.folder, session.title
        return record

    def _live_record(self, session_id: str) -> WorkRecord:
        record = self._keeper.record_of(session_id)
        if record is None:
            raise AgreedMissing()
        return record

    async def _scrubber(self, session: SessionSummary) -> Callable[[str], str]:
        record = self._keeper.record_of(session.id)
        candidates = (session.workspace_path, session.copy_of, record.project if record else None)
        folders = tuple(dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder)))
        # Ensure the session net is initialized even right after a helper restart.
        if folders and not self._agent.nets.knows(session.id):
            await self._agent.nets.begin(session.id, *folders)
        # Merge fresh disk values and net values into one map so longest matches win across both sets.
        merged = await _fresh_values(folders)
        _merge_net_values(merged, self._agent.nets, session.id)

        def scrub(text: str) -> str:
            return self._agent.nets.out_of(session.id, merged.out_of(text))

        return scrub


async def _fresh_values(folders: tuple[str, ...]) -> Values:
    values = Values()
    seen_roots: set[str] = set()
    seen_dirs: set[str] = set()
    seen_paths: set[str] = set()
    root_dirs: list[str] = []
    env_dirs: list[str] = []
    env_files: list[tuple[str, str]] = []
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        real_folder = os.path.realpath(folder)
        if real_folder not in seen_dirs:
            seen_dirs.add(real_folder)
            root_dirs.append(real_folder)
        root = await ask(folder, "rev-parse", "--show-toplevel") or folder
        real_root = os.path.realpath(root)
        if real_root in seen_roots:
            continue
        seen_roots.add(real_root)
        if real_root not in seen_dirs:
            seen_dirs.add(real_root)
            root_dirs.append(real_root)
        kept = await files_with_keys(real_root)
        secret_paths = await _secret_paths_in(real_root, kept.has_git)
        for rel in dict.fromkeys((*kept.paths, *secret_paths)):
            full = os.path.realpath(os.path.join(real_root, rel))
            if full not in seen_paths:
                seen_paths.add(full)
                env_files.append((full, rel))
            parent = os.path.dirname(full)
            if parent not in seen_dirs:
                seen_dirs.add(parent)
                env_dirs.append(parent)
    scan_dirs = [*root_dirs, *env_dirs[:_MOST_FOLDERS]]
    if env_files or scan_dirs:
        await asyncio.to_thread(_learn_all, values, env_files, scan_dirs, seen_paths)
    return values


async def _secret_paths_in(real_root: str, has_git: bool) -> list[str]:
    """All `looks_secret` paths under `real_root`, skipping tool folders and respecting walk bounds."""
    if not has_git:
        found = await asyncio.to_thread(walk, real_root)
        return sorted(
            {unicodedata.normalize("NFC", path) for path in found if looks_secret(path)},
            key=lambda path: (path.count("/"), path),
        )[:_MOST_SECRET_FILES]
    in_git, new, ignored = await asyncio.gather(
        listed(real_root, "--cached", "--", *COULD_HOLD_KEYS),
        listed(real_root, "--others", "--exclude-standard", "--", *COULD_HOLD_KEYS),
        listed(real_root, "--others", "--ignored", "--exclude-standard", "--directory"),
    )
    direct = [
        unicodedata.normalize("NFC", path)
        for group in (in_git or (), new or (), ignored or ())
        for path in group
        if path and not path.endswith("/") and looks_secret(path)
    ]
    ignored_dirs = [
        path.rstrip("/")
        for path in (ignored or ())
        if path.endswith("/")
        and path.rstrip("/")
        and not any(part in TOOL_FOLDERS or part == ".git" for part in Path(path.rstrip("/")).parts)
    ]
    if ignored_dirs:
        direct.extend(await asyncio.to_thread(_walk_secret_dirs, real_root, ignored_dirs))
    return sorted(set(direct), key=lambda path: (path.count("/"), path))[:_MOST_SECRET_FILES]


def _walk_secret_dirs(real_root: str, dirs: list[str]) -> list[str]:
    found: list[str] = []
    seen = 0
    until = time.monotonic() + _WALKS
    for rel_dir in dirs:
        base = os.path.join(real_root, rel_dir)
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        for folder, folders, names in os.walk(base):
            folders[:] = sorted(name for name in folders if name not in TOOL_FOLDERS and name != ".git")
            inside = os.path.relpath(folder, real_root).replace(os.sep, "/")
            here = "" if inside == "." else inside
            for name in sorted(names):
                seen += 1
                if name == ".DS_Store":
                    continue
                rel = unicodedata.normalize("NFC", f"{here}/{name}" if here else name)
                if looks_secret(rel):
                    found.append(rel)
                if seen > _MOST_WALKED or len(found) >= _MOST_SECRET_FILES or time.monotonic() > until:
                    return found
    return found


def _learn_all(
    values: Values,
    env_files: list[tuple[str, str]],
    scan_dirs: list[str],
    seen_paths: set[str],
) -> None:
    for full, rel in env_files:
        _learn_file(values, full, rel)
    for folder in scan_dirs:
        try:
            with os.scandir(folder) as entries:
                paths = [(entry.path, entry.name) for entry in entries if looks_secret(entry.name)]
        except OSError:
            continue
        for path, name in paths:
            real = os.path.realpath(path)
            if real in seen_paths:
                continue
            seen_paths.add(real)
            _learn_file(values, real, name)


def _merge_net_values(target: Values, nets: Any, session_id: str) -> None:
    nets_of = getattr(nets, "_of", None)
    net = nets_of.get(session_id) if isinstance(nets_of, dict) else None
    shared_fn = getattr(nets, "_shared_values", None)
    shared = shared_fn() if callable(shared_fn) else None
    if net is not None:
        if isinstance(shared, Values):
            sync = getattr(net, "sync", None)
            if callable(sync):
                sync(shared)
            _merge_values(target, shared)
        net_values = getattr(net, "values", None)
        if isinstance(net_values, Values):
            _merge_values(target, net_values)
    elif isinstance(shared, Values):
        _merge_values(target, shared)


def _merge_values(target: Values, source: Values) -> None:
    if hasattr(source, "snapshot_with_version"):
        _, entries = source.snapshot_with_version()
    else:
        names = getattr(source, "_names", None)
        entries = dict(names) if isinstance(names, dict) else {}
    if not entries:
        return
    before = len(target._names)
    for piece, name in entries.items():
        target._names.setdefault(piece, name)
    if len(target._names) > before:
        target._longest_first = sorted(target._names, key=len, reverse=True)


def _learn_file(values: Values, path: str, name: str) -> None:
    try:
        found = os.stat(path)
        if found.st_size > LARGEST or not stat.S_ISREG(found.st_mode):
            return
        if is_elsewhere(found):
            return
        with open(path, "rb") as file:
            data = file.read(LARGEST)
        values.learn(name, texts.read(data)[0])
    except (OSError, texts.NotText):
        return


def _scrub_agreed(agreed: Agreed, scrub: Callable[[str], str]) -> Agreed:
    return agreed.model_copy(
        update={
            "goal": scrub(agreed.goal),
            "decisions": [scrub(item) for item in agreed.decisions],
            "boundaries": [scrub(item) for item in agreed.boundaries],
            "checks": [scrub(name) for name in agreed.checks],
        }
    )


def _scrub_try(entry: FailedTry, scrub: Callable[[str], str]) -> FailedTry:
    return entry.model_copy(
        update={
            "agent_id": scrub(entry.agent_id),
            "summary": scrub(entry.summary),
            "reason": scrub(entry.reason),
            "files": [scrub(path) for path in entry.files],
            "kind": scrub(entry.kind),
        }
    )
