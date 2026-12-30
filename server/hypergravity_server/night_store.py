"""Queue store, shift settings, secret scrubbing, and journal adapter for night shift.

`night_shifts` and `night_tasks` hold shift settings and queue metadata only (no `night_events`
table and no cascading foreign key on `sessions`). Task/run/step/journal transitions commit
atomically through `Database._run_write()` with `PRAGMA synchronous = FULL`, while open-run
reads, standalone journal appends, and `ENOSPC` (`rule_globals.disk_paused`) state route through
`rules_store.py` with `owner_kind = "night"`.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sqlite3
import stat
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, TypeVar
from weakref import WeakKeyDictionary

import aiosqlite

from .disk_space import is_disk_full_error as is_enospc_error
from . import git_work, words
from . import i18n
from .db import Database, utc_now
from .files import text as texts
from .files.hiding import Values, _is_worth_it, looks_secret, without_secrets
from .files.net import Nets, _Net, combine_values, get_global_values
from .files.spots import Refused
from .files.where import LARGEST, files_with_keys
from .git_run import GitProblem, ask
from .last_change import last_change
from .models import title_for
from .night_power import NIGHT_DISK_FLOOR_GB
from .platform import is_elsewhere
from .rules_file import STEP_EFFECTS
from .rules_store import RulesStore, _cap_result_json, _history, _journal_labels, step_idempotency_key

T = TypeVar("T")

OWNER_KIND_NIGHT = "night"
DEFAULT_MORNING_HOUR = 7
MIN_MORNING_HOUR = 0
MAX_MORNING_HOUR = 23
DEFAULT_DISK_FLOOR_GB = NIGHT_DISK_FLOOR_GB
MIN_DISK_FLOOR_GB = 1.0
MAX_DISK_FLOOR_GB = 100.0

SHIFT_STATES: frozenset[str] = frozenset(
    {"draft", "working", "paused", "stopping", "stopped", "completed"}
)
ACTIVE_SHIFT_STATES: frozenset[str] = frozenset({"working", "paused", "stopping"})
TASK_STATES: frozenset[str] = frozenset(
    {
        "queued",
        "waiting",
        "session_created",
        "dispatching",
        "running",
        "checking",
        "ready",
        "needs_you",
        "not_done",
        "skipped",
    }
)
TERMINAL_TASK_STATES: frozenset[str] = frozenset({"ready", "needs_you", "not_done", "skipped"})
OPEN_TASK_STATES: frozenset[str] = TASK_STATES - TERMINAL_TASK_STATES
REORDERABLE_TASK_STATES: frozenset[str] = frozenset({"queued", "waiting"})
TASK_SOURCES: frozenset[str] = frozenset({"composer", "issue", "open_point"})
FIT_STATES: frozenset[str] = frozenset({"fits", "waits"})
ALLOWED_AGENT_MODES: frozenset[str] = frozenset({"ask", "plan", "agent", "auto"})
ALLOWED_SANDBOX_POLICIES: frozenset[str] = frozenset({"workspace", "read_only"})
PENDING_KINDS: frozenset[str] = frozenset(
    {"approval", "question", "secret", "clash", "tests_bent", "rounds_exhausted", "guard"}
)

_MOST_SECRET_FOLDERS = 40
_SKIP_SCRUB_KEYS: frozenset[str] = frozenset(
    {
        "type",
        "sha256",
        "payload_sha256",
        "idempotency_key",
        "event_kind",
        "owner_kind",
        "state",
        "effect",
        "source",
        "base_commit",
        "fit",
        "fit_state",
        "agent_mode",
        "sandbox_policy",
        "pending_kind",
        "why",
    }
)

# Redact PEM blocks/headers, URL query/userinfo secrets, and spaced assignments before
# `files.hiding.without_secrets` (which is outside piece 2's editable files).
_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r"(?:.*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r"|(?:\r?\n(?:Proc-Type|DEK-Info):[^\r\n]*)*(?:\r?\n[A-Za-z0-9+/=]{16,})*"
    r"(?:\r?\n[A-Za-z0-9+/=]*={1,2})?)",
    re.DOTALL,
)
_QUERY_PARAM_RE = re.compile(r"([?&;])([\w.-]+)=([^&;#\s\"'`<>()]+)", re.ASCII)
_URL_USERINFO_RE = re.compile(r"(://[^/\s:@]*:)([^/\s@]+)(@)", re.ASCII)
_INLINE_ASSIGN_RE = re.compile(
    r"([\w.-]+)([ \t]*=[ \t]*)([^\s\"'`,;<>()=“”‘’\[\]{}=]{6,}=*)",
    re.ASCII,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS night_shifts (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    morning_hour INTEGER NOT NULL,
    disk_floor_gb REAL NOT NULL,
    only_when_idle INTEGER NOT NULL,
    started_at TEXT,
    ended_at TEXT,
    stop_reason TEXT,
    report_json TEXT,
    report_seen INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS night_tasks (
    id TEXT PRIMARY KEY,
    shift_id TEXT,
    project TEXT NOT NULL,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    source TEXT NOT NULL,
    source_ref TEXT,
    preferred_agent TEXT,
    preferred_model TEXT,
    assigned_agent TEXT,
    agent_mode TEXT NOT NULL DEFAULT 'agent',
    sandbox_policy TEXT NOT NULL DEFAULT 'workspace',
    auto_approve INTEGER NOT NULL DEFAULT 1,
    fit_state TEXT NOT NULL,
    defer_reason TEXT,
    position INTEGER NOT NULL,
    state TEXT NOT NULL,
    session_id TEXT,
    copy_path TEXT,
    base_commit TEXT,
    dispatch_msg_count INTEGER,
    run_started_at TEXT,
    pending_kind TEXT,
    pending_text TEXT,
    resumed_count INTEGER NOT NULL DEFAULT 0,
    outcome_reason TEXT,
    cost_usd REAL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_night_tasks_shift_pos
    ON night_tasks(shift_id, position);

CREATE INDEX IF NOT EXISTS idx_night_tasks_state_pos
    ON night_tasks(state, position);

CREATE INDEX IF NOT EXISTS idx_night_tasks_session
    ON night_tasks(session_id);

CREATE INDEX IF NOT EXISTS idx_night_shifts_state_updated
    ON night_shifts(state, updated_at DESC);
"""


class NightStoreError(RuntimeError):
    """Base error raised by night-shift persistence helpers."""


class NightNonGitError(NightStoreError):
    """Raised when a task points at a missing or non-Git folder."""

    status_code = 409

    def __init__(self, detail: str = words.NIGHT_NEEDS_GIT) -> None:
        super().__init__(detail)
        self.detail = detail


class NightNotFoundError(NightStoreError):
    """Raised when a requested night shift, task, run, or step is absent."""

    status_code = 404

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NightConflictError(NightStoreError):
    """Raised when a night-shift action conflicts with current state or ownership."""

    status_code = 409

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NightValidationError(NightStoreError):
    """Raised when night-shift settings or task fields are invalid."""

    status_code = 422

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _learn_secret_file(values: Values, seen: set[str], path: str) -> None:
    real = os.path.realpath(path)
    if real in seen:
        return
    try:
        info = os.stat(real)
        if not stat.S_ISREG(info.st_mode) or info.st_size > LARGEST:
            return
        if is_elsewhere(info):
            return
        with open(real, "rb") as file:
            opened = os.fstat(file.fileno())
            if not stat.S_ISREG(opened.st_mode) or opened.st_size > LARGEST:
                return
            if is_elsewhere(opened):
                return
            data = file.read(LARGEST)
        seen.add(real)
        values.learn(real, texts.read(data)[0])
    except (OSError, texts.NotText):
        return


def _learn_all(values: Values, seen: set[str], paths: Sequence[str]) -> None:
    for path in paths:
        _learn_secret_file(values, seen, path)


def _scan_dir_secrets(values: Values, seen: set[str], folders: Sequence[str]) -> None:
    for folder in folders:
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if looks_secret(entry.name):
                        _learn_secret_file(values, seen, entry.path)
        except OSError:
            continue


# A directory changes when a file is added, replaced or removed. Editing a
# file in place only changes the file itself, even deep inside a project.
_Marks = dict[str, tuple[int, int, int, int, int]]


def _mark(path: str) -> tuple[int, int, int, int, int]:
    info = os.stat(path)
    changed = info.st_ctime_ns if stat.S_ISDIR(info.st_mode) else last_change(os.path.realpath(path), info)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, changed


def _unchanged(marks: _Marks) -> bool:
    try:
        return bool(marks) and all(_mark(path) == stamp for path, stamp in marks.items())
    except OSError:
        return False


def _marks(root: str) -> _Marks:
    # Cache only complete scans of project roots. Subfolders may inherit
    # secrets from a parent, and a non-project may even be the home folder.
    if not os.path.exists(os.path.join(root, ".git")) or Path.home().resolve().is_relative_to(root):
        return {}
    marks: _Marks = {}
    pending = [root]
    try:
        while pending:
            folder = pending.pop()
            marks[folder] = _mark(folder)
            with os.scandir(folder) as entries:
                for item in entries:
                    if item.name == ".git":
                        continue
                    if item.is_dir(follow_symlinks=False):
                        pending.append(item.path)
                    elif looks_secret(item.name) or item.name == ".gitignore":
                        marks[item.path] = _mark(item.path)
                    if len(marks) + len(pending) > 4096:
                        return {}
    except OSError:
        return {}
    return marks


async def load_project_values(*folders: str | None) -> Values:
    """Freshly load secret values from project key files via `files_with_keys`."""
    values = Values()
    home = Path.home().resolve()
    seen_roots: set[str] = set()
    seen_files: set[str] = set()
    scan_dirs: list[str] = []

    for raw in folders:
        if not raw:
            continue
        folder = os.path.realpath(raw)
        if not os.path.isdir(folder):
            continue
        scan_dirs.append(folder)
        top = await ask(folder, "rev-parse", "--show-toplevel")
        root = os.path.realpath(top or folder)
        if root in seen_roots:
            continue
        seen_roots.add(root)
        scan_dirs.append(root)
        # Never walk the entire home folder when it has no Git repository.
        if top is None and home.is_relative_to(Path(root)):
            continue
        try:
            kept = await files_with_keys(root)
        except (OSError, ValueError):
            continue
        abs_paths = [os.path.join(root, rel) for rel in kept.paths]
        for rel in kept.paths[:_MOST_SECRET_FOLDERS]:
            parent = os.path.dirname(os.path.join(root, rel))
            if parent:
                scan_dirs.append(parent)
        await asyncio.to_thread(_learn_all, values, seen_files, abs_paths)

    await asyncio.to_thread(_scan_dir_secrets, values, seen_files, list(dict.fromkeys(scan_dirs)))
    return values


def _without_secrets(text: str) -> str:
    prefix = "__hgx_"
    while prefix in text:
        prefix += "x_"
    masked: list[tuple[str, str]] = []

    def _mask(replacement: str) -> str:
        # Space-delimited sentinels keep `files.hiding.without_secrets` from consuming neighbors
        # like `&mode=test` or turning `https://user:...@host` into bare `...`.
        token = f" {prefix}{len(masked)} "
        masked.append((token, replacement))
        return token

    def _redact_query(match: re.Match[str]) -> str:
        if not _is_worth_it(match.group(2), match.group(3)):
            return match.group(0)
        return _mask(f"{match.group(1)}{match.group(2)}=...")

    def _redact_userinfo(match: re.Match[str]) -> str:
        if not _is_worth_it("PASSWORD", match.group(2)):
            return match.group(0)
        return _mask(f"{match.group(1)}...{match.group(3)}")

    def _redact_assign(match: re.Match[str]) -> str:
        if not _is_worth_it(match.group(1), match.group(3)):
            return match.group(0)
        return _mask(f"{match.group(1)}{match.group(2)}...")

    cleaned = _PRIVATE_KEY_BLOCK_RE.sub(lambda _m: _mask("..."), text)
    cleaned = _QUERY_PARAM_RE.sub(_redact_query, cleaned)
    cleaned = _URL_USERINFO_RE.sub(_redact_userinfo, cleaned)
    cleaned = _INLINE_ASSIGN_RE.sub(_redact_assign, cleaned)
    cleaned = without_secrets(cleaned)
    for token, replacement in masked:
        cleaned = cleaned.replace(token, replacement)
    return cleaned


def _scrub_text_with(
    text: str,
    values: Values | None,
    *,
    nets: Nets | None = None,
    session_ids: Sequence[str] = (),
) -> str:
    cleaned = values.out_of(text) if values is not None else text
    cleaned = _without_secrets(cleaned)
    if nets is not None:
        for sid in session_ids:
            cleaned = str(nets.out_of(sid, cleaned))
    return cleaned


def _scrub_opt(
    text: str | None,
    values: Values | None,
    *,
    nets: Nets | None = None,
    session_ids: Sequence[str] = (),
) -> str | None:
    if text is None:
        return None
    return _scrub_text_with(text, values, nets=nets, session_ids=session_ids)


def _should_skip_scrub(key: str) -> bool:
    return key in _SKIP_SCRUB_KEYS or key == "id" or key.endswith("_id")


def _scrub_json_value(
    value: Any,
    values: Values | None,
    key: str = "",
    *,
    nets: Nets | None = None,
    session_ids: Sequence[str] = (),
) -> Any:
    if isinstance(value, str):
        if _should_skip_scrub(key):
            return value
        return _scrub_text_with(value, values, nets=nets, session_ids=session_ids)
    if isinstance(value, Mapping):
        return {
            str(k): _scrub_json_value(v, values, str(k), nets=nets, session_ids=session_ids)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [
            _scrub_json_value(item, values, key, nets=nets, session_ids=session_ids)
            for item in value
        ]
    if isinstance(value, tuple):
        return [
            _scrub_json_value(item, values, key, nets=nets, session_ids=session_ids)
            for item in value
        ]
    return value


def _serialize_scrubbed_json(
    value: Mapping[str, Any] | list[Any] | str | None,
    values: Values | None,
    *,
    nets: Nets | None = None,
    session_ids: Sequence[str] = (),
) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return json.dumps(
                _scrub_text_with(value, values, nets=nets, session_ids=session_ids),
                ensure_ascii=False,
            )
        return json.dumps(
            _scrub_json_value(parsed, values, nets=nets, session_ids=session_ids),
            ensure_ascii=False,
        )
    return json.dumps(
        _scrub_json_value(value, values, nets=nets, session_ids=session_ids),
        ensure_ascii=False,
    )


async def verify_git_project(folder: str) -> str:
    """Return the canonical Git project root for `folder`, or raise `NightNonGitError`."""
    if not isinstance(folder, str) or not folder.strip():
        raise NightNonGitError(words.NIGHT_NEEDS_GIT)
    resolved = os.path.realpath(Path(folder).expanduser())
    if not os.path.isdir(resolved):
        raise NightNonGitError(words.NIGHT_NEEDS_GIT)
    inside = await ask(resolved, "rev-parse", "--is-inside-work-tree")
    if inside != "true":
        raise NightNonGitError(words.NIGHT_NEEDS_GIT)
    top = await ask(resolved, "rev-parse", "--show-toplevel")
    if not top:
        raise NightNonGitError(words.NIGHT_NEEDS_GIT)
    try:
        canonical = await git_work.project_of(top)
    except GitProblem as exc:
        raise NightNonGitError(words.NIGHT_NEEDS_GIT) from exc
    return os.path.realpath(canonical)


def _validate_morning_hour(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise NightValidationError("Morning hour must be an integer between 0 and 23.")
    if not (MIN_MORNING_HOUR <= value <= MAX_MORNING_HOUR):
        raise NightValidationError("Morning hour must be between 0 and 23.")
    return value


def _validate_disk_floor(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NightValidationError("Disk floor must be a number between 1 and 100 GB.")
    floor = float(value)
    if not math.isfinite(floor) or not (MIN_DISK_FLOOR_GB <= floor <= MAX_DISK_FLOOR_GB):
        raise NightValidationError("Minimum free disk space must be between 1 and 100 GB.")
    return floor


def _validate_choice(value: str, allowed: frozenset[str], label: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise NightValidationError(f"Unsupported {label}: {value!r}")
    return value


def _validate_policy(agent_mode: str, sandbox_policy: str) -> tuple[str, str]:
    mode = _validate_choice(agent_mode, ALLOWED_AGENT_MODES, "agent_mode")
    if sandbox_policy == "unrestricted":
        raise NightValidationError("Night shift does not allow unrestricted sandbox policy.")
    policy = _validate_choice(sandbox_policy, ALLOWED_SANDBOX_POLICIES, "sandbox_policy")
    return mode, policy


def _shift_from_row(row: aiosqlite.Row) -> dict[str, Any]:
    item = dict(row)
    i18n.read_text(item, "stop_reason")
    item["only_when_idle"] = bool(item["only_when_idle"])
    item["report_seen"] = bool(item["report_seen"])
    return item


def _task_from_row(row: aiosqlite.Row) -> dict[str, Any]:
    item = dict(row)
    i18n.read_text(item, "outcome_reason")
    i18n.read_text(item, "defer_reason")
    item["auto_approve"] = bool(item["auto_approve"])
    return item


def _default_settings_from(row: aiosqlite.Row | None) -> tuple[int, float, int]:
    if row is None:
        return DEFAULT_MORNING_HOUR, DEFAULT_DISK_FLOOR_GB, 0
    return int(row["morning_hour"]), float(row["disk_floor_gb"]), int(bool(row["only_when_idle"]))


async def _verify_run_conn(conn: aiosqlite.Connection, run_id: str, task_id: str) -> dict[str, Any]:
    async with conn.execute("SELECT * FROM rule_runs WHERE run_id = ?", (run_id,)) as cur:
        row = await cur.fetchone()
    if row is None:
        raise NightNotFoundError(f"Night run not found: {run_id}")
    run = dict(row)
    if run.get("owner_kind") != OWNER_KIND_NIGHT or run.get("owner_id") != task_id:
        raise NightConflictError(f"Run {run_id} does not belong to night task {task_id}.")
    return run


async def _verify_step_conn(
    conn: aiosqlite.Connection,
    step_run_id: str,
    task_id: str,
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    async with conn.execute("SELECT * FROM rule_step_runs WHERE step_run_id = ?", (step_run_id,)) as cur:
        row = await cur.fetchone()
    if row is None:
        raise NightNotFoundError(f"Night step not found: {step_run_id}")
    step = dict(row)
    if step.get("owner_kind") != OWNER_KIND_NIGHT or step.get("owner_id") != task_id:
        raise NightConflictError(f"Step {step_run_id} does not belong to night task {task_id}.")
    if run_id is not None and str(step.get("run_id")) != run_id:
        raise NightConflictError(f"Step {step_run_id} does not belong to run {run_id}.")
    return step


async def _insert_journal_event_conn(
    conn: aiosqlite.Connection,
    *,
    run_id: str,
    owner_id: str,
    event_kind: str,
    step_run_id: str | None = None,
    detail_json: str | None = None,
    source: object = None,
    created_at: str,
) -> dict[str, Any]:
    cur = await conn.execute(
        """
        INSERT INTO rule_journal_events (
            run_id, owner_kind, owner_id, step_run_id, event_kind, detail_json, created_at, labels_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (run_id, OWNER_KIND_NIGHT, owner_id, step_run_id, event_kind, detail_json, created_at,
         _journal_labels(source, detail_json)),
    )
    return {
        "seq": int(cur.lastrowid),
        "run_id": run_id,
        "owner_kind": OWNER_KIND_NIGHT,
        "owner_id": owner_id,
        "step_run_id": step_run_id,
        "event_kind": event_kind,
        "detail_json": detail_json,
        "created_at": created_at,
    }


class NightStore:
    """Async store for night-shift queues and settings, backed by `rules_store.py` for journaling."""

    def __init__(
        self,
        db: Database,
        *,
        rules_store: RulesStore | None = None,
        nets: Nets | None = None,
    ) -> None:
        self.db = db
        self.rules_store = rules_store if rules_store is not None else RulesStore(db)
        self.nets = nets
        self._ready_for: str | None = None
        self._schema_lock = asyncio.Lock()
        self._values_lock = asyncio.Lock()
        self._values: dict[str, tuple[_Marks, Values]] = {}
        self._watching: WeakKeyDictionary[_Net, tuple[str, ...]] = WeakKeyDictionary()

    async def ensure_schema(self) -> None:
        """Lazily initialize `night_shifts` and `night_tasks` through `Database._run_write()`."""
        target = str(self.db.db_path)
        if self._ready_for == target:
            return
        async with self._schema_lock:
            if self._ready_for == target:
                return

            async def _op() -> None:
                async with self.db._connect() as conn:
                    await conn.executescript(_SCHEMA_SQL)
                    for table, fields in (
                        ("night_shifts", ("stop_reason_json",)),
                        ("night_tasks", ("outcome_reason_json", "defer_reason_json", "preferred_model")),
                    ):
                        async with conn.execute(f"PRAGMA table_info({table})") as cur:
                            columns = {row[1] for row in await cur.fetchall()}
                        for field in fields:
                            if field not in columns:
                                await conn.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT")
                    await self.db._configure_conn(conn, synchronous="FULL")
                    await conn.commit()

            await self._run_write(_op)
            self._ready_for = target

    async def _run_write(self, fn: Callable[[], Awaitable[T]]) -> T:
        try:
            return await self.db._run_write(fn)
        except BaseException as exc:
            if is_enospc_error(exc):
                with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                    await self.rules_store.set_globals(disk_paused=True)
            raise

    async def project_values(self, folders: Sequence[str]) -> Values:
        """Share folder scans across journal writes, never session or global state."""
        values = Values()
        async with self._values_lock:
            for folder in folders:
                marks, known = self._values.get(folder, ({}, Values()))
                if not await asyncio.to_thread(_unchanged, marks):
                    marks = await asyncio.to_thread(_marks, folder)
                    fresh = await load_project_values(folder)
                    known.merge(fresh)
                    # Keep the marks from before discovery. A concurrent change
                    # must still trigger a fresh scan on the next write.
                    if folder not in self._values and len(self._values) >= 64:
                        del self._values[next(iter(self._values))]
                    self._values[folder] = marks, known
                    # A new nested key file needs a new watch and Git exclusion.
                    for net, watched in list(self._watching.items()):
                        if folder in watched:
                            del self._watching[net]
                values.merge(known)
        return values

    async def watch_session(self, sid: str, folders: Sequence[str], nets: Nets) -> None:
        net = nets._of.get(sid)
        paths = tuple(os.path.realpath(folder) for folder in folders)
        if net is not None and self._watching.get(net) == paths:
            # The runner can request a watch before the next journal write.
            marks = [self._values[p][0] for p in paths if p in self._values]
            if len(marks) == len(paths) and await asyncio.to_thread(lambda: all(map(_unchanged, marks))):
                if nets._of.get(sid) is net and self._watching.get(net) == paths:
                    return
        await nets.begin(sid, *folders)
        if (net := nets._of.get(sid)) is not None:
            self._watching[net] = paths

    async def _scrub_values(
        self,
        folders: Sequence[str | None],
        *,
        extra_values: Values | None = None,
        session_id: str | None = None,
        session_ids: Sequence[str | None] = (),
    ) -> tuple[Values | None, tuple[str, ...]]:
        clean_folders = list(dict.fromkeys(os.path.realpath(f) for f in folders if f and os.path.isdir(f)))
        all_sids = tuple(dict.fromkeys(str(s) for s in (session_id, *session_ids) if s))
        # A report needs the union of all values. Registering every copy with
        # every session would scan the entire shift once per task.
        project_values = await self.project_values(clean_folders)
        if self.nets is not None and session_id and clean_folders:
            await self.watch_session(session_id, clean_folders, self.nets)
        net_values: list[Values] = []
        if self.nets is not None and all_sids:
            net_map = getattr(self.nets, "_of", None)
            if isinstance(net_map, Mapping):
                for sid in all_sids:
                    net = net_map.get(sid)
                    if net is None:
                        continue
                    look = getattr(net, "look", None)
                    if callable(look):
                        look()
                    vals = getattr(net, "values", None)
                    if isinstance(vals, Values):
                        net_values.append(vals)
        combined = combine_values(project_values, *net_values, get_global_values(), extra_values)
        return combined, all_sids

    # ------------------------------------------------------------------ shifts & settings

    async def get_or_create_draft_shift(self) -> dict[str, Any]:
        await self.ensure_schema()
        now = utc_now()

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT * FROM night_shifts WHERE state = 'draft' ORDER BY updated_at DESC, rowid DESC LIMIT 1"
                    ) as cur:
                        row = await cur.fetchone()
                    if row is not None:
                        await conn.execute("COMMIT")
                        return _shift_from_row(row)
                    async with conn.execute(
                        "SELECT morning_hour, disk_floor_gb, only_when_idle FROM night_shifts "
                        "ORDER BY updated_at DESC, rowid DESC LIMIT 1"
                    ) as cur:
                        latest = await cur.fetchone()
                    morning_hour, disk_floor_gb, only_when_idle = _default_settings_from(latest)
                    sid = f"ns-{uuid.uuid4().hex[:12]}"
                    await conn.execute(
                        """
                        INSERT INTO night_shifts (
                            id, state, morning_hour, disk_floor_gb, only_when_idle,
                            started_at, ended_at, stop_reason, report_json, report_seen, updated_at
                        ) VALUES (?, 'draft', ?, ?, ?, NULL, NULL, NULL, NULL, 0, ?)
                        """,
                        (sid, morning_hour, disk_floor_gb, only_when_idle, now),
                    )
                    async with conn.execute("SELECT * FROM night_shifts WHERE id = ?", (sid,)) as cur:
                        created = await cur.fetchone()
                    await conn.execute("COMMIT")
                    assert created is not None
                    return _shift_from_row(created)
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def create_shift(
        self,
        *,
        morning_hour: int = DEFAULT_MORNING_HOUR,
        disk_floor_gb: float = DEFAULT_DISK_FLOOR_GB,
        only_when_idle: bool = False,
        state: str = "draft",
        shift_id: str | None = None,
    ) -> dict[str, Any]:
        await self.ensure_schema()
        hour = _validate_morning_hour(morning_hour)
        floor = _validate_disk_floor(disk_floor_gb)
        if not isinstance(only_when_idle, bool):
            raise NightValidationError("only_when_idle must be a boolean.")
        valid_state = _validate_choice(state, SHIFT_STATES, "shift state")
        sid = shift_id or f"ns-{uuid.uuid4().hex[:12]}"
        now = utc_now()

        async def _op() -> dict[str, Any]:
            async with self.db._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute(
                    """
                    INSERT INTO night_shifts (
                        id, state, morning_hour, disk_floor_gb, only_when_idle,
                        started_at, ended_at, stop_reason, report_json, report_seen, updated_at
                    ) VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, 0, ?)
                    """,
                    (sid, valid_state, hour, floor, int(only_when_idle), now),
                )
                await conn.commit()
                async with conn.execute("SELECT * FROM night_shifts WHERE id = ?", (sid,)) as cur:
                    row = await cur.fetchone()
                assert row is not None
                return _shift_from_row(row)

        return await self._run_write(_op)

    async def get_shift(self, shift_id: str) -> dict[str, Any] | None:
        await self.ensure_schema()
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute("SELECT * FROM night_shifts WHERE id = ?", (shift_id,)) as cur:
                row = await cur.fetchone()
        return _shift_from_row(row) if row is not None else None

    async def get_current_shift(self) -> dict[str, Any] | None:
        """Return the active shift (`working`/`paused`/`stopping`), else the latest draft shift."""
        await self.ensure_schema()
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                """
                SELECT * FROM night_shifts
                WHERE state IN ('working', 'paused', 'stopping')
                ORDER BY updated_at DESC, rowid DESC LIMIT 1
                """
            ) as cur:
                active = await cur.fetchone()
            if active is not None:
                return _shift_from_row(active)
            async with conn.execute(
                "SELECT * FROM night_shifts WHERE state = 'draft' ORDER BY updated_at DESC, rowid DESC LIMIT 1"
            ) as cur:
                draft = await cur.fetchone()
        return _shift_from_row(draft) if draft is not None else None

    async def get_last_report_shift(self) -> dict[str, Any] | None:
        await self.ensure_schema()
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                """
                SELECT * FROM night_shifts
                WHERE report_json IS NOT NULL
                ORDER BY COALESCE(ended_at, updated_at) DESC, rowid DESC LIMIT 1
                """
            ) as cur:
                row = await cur.fetchone()
        return _shift_from_row(row) if row is not None else None

    async def update_settings(
        self,
        *,
        morning_hour: int | None = None,
        disk_floor_gb: float | None = None,
        only_when_idle: bool | None = None,
    ) -> dict[str, Any]:
        await self.ensure_schema()
        fields: dict[str, Any] = {}
        if morning_hour is not None:
            fields["morning_hour"] = _validate_morning_hour(morning_hour)
        if disk_floor_gb is not None:
            fields["disk_floor_gb"] = _validate_disk_floor(disk_floor_gb)
        if only_when_idle is not None:
            if not isinstance(only_when_idle, bool):
                raise NightValidationError("only_when_idle must be a boolean.")
            fields["only_when_idle"] = int(only_when_idle)

        target = await self.get_current_shift()
        if target is None:
            target = await self.get_or_create_draft_shift()
        if not fields:
            return target
        fields["updated_at"] = utc_now()
        shift_id = str(target["id"])

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    clause = ", ".join(f"{col} = ?" for col in fields)
                    await conn.execute(
                        f"UPDATE night_shifts SET {clause} WHERE id = ?",
                        [*fields.values(), shift_id],
                    )
                    async with conn.execute("SELECT * FROM night_shifts WHERE id = ?", (shift_id,)) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    assert row is not None
                    return _shift_from_row(row)
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def _shift_context(
        self, shift_id: str, extra_folders: Sequence[str] = ()
    ) -> tuple[list[str], list[str]]:
        folders: list[str] = []
        session_ids: list[str] = []
        async with self.db._connect() as conn:
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT copy_path, project, session_id FROM night_tasks WHERE shift_id = ?",
                (shift_id,),
            ) as cur:
                for copy_path, project, session_id in await cur.fetchall():
                    if copy_path:
                        folders.append(str(copy_path))
                    if project:
                        folders.append(str(project))
                    if session_id:
                        session_ids.append(str(session_id))
        folders.extend(extra_folders)
        return list(dict.fromkeys(folders)), list(dict.fromkeys(session_ids))

    async def update_shift(
        self,
        shift_id: str,
        *,
        state: str | None = None,
        started_at: str | None = None,
        ended_at: str | None = None,
        stop_reason: str | None = None,
        report_json: Mapping[str, Any] | list[Any] | str | None = None,
        report_seen: bool | None = None,
        extra_values: Values | None = None,
        project_folders: Sequence[str] = (),
    ) -> dict[str, Any] | None:
        await self.ensure_schema()
        fields: dict[str, Any] = {}
        if state is not None:
            fields["state"] = _validate_choice(state, SHIFT_STATES, "shift state")
        if started_at is not None:
            fields["started_at"] = started_at
        if ended_at is not None:
            fields["ended_at"] = ended_at
        if report_seen is not None:
            if not isinstance(report_seen, bool):
                raise NightValidationError("report_seen must be a boolean.")
            fields["report_seen"] = int(report_seen)
        if stop_reason is not None or report_json is not None:
            folders, session_ids = await self._shift_context(shift_id, project_folders)
            values, sids = await self._scrub_values(
                folders,
                extra_values=extra_values,
                session_ids=session_ids,
            )
            if stop_reason is not None:
                clean = _scrub_opt(stop_reason, values, nets=self.nets, session_ids=sids)
                fields["stop_reason"], fields["stop_reason_json"] = i18n.saved_text(stop_reason, clean)
            if report_json is not None:
                fields["report_json"] = _serialize_scrubbed_json(
                    report_json, values, nets=self.nets, session_ids=sids
                )
        if not fields:
            return await self.get_shift(shift_id)
        fields["updated_at"] = utc_now()

        async def _op() -> dict[str, Any] | None:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    clause = ", ".join(f"{col} = ?" for col in fields)
                    cur = await conn.execute(
                        f"UPDATE night_shifts SET {clause} WHERE id = ?",
                        [*fields.values(), shift_id],
                    )
                    if not cur.rowcount:
                        await conn.execute("ROLLBACK")
                        return None
                    async with conn.execute("SELECT * FROM night_shifts WHERE id = ?", (shift_id,)) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    return _shift_from_row(row) if row is not None else None
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def mark_report_seen(self, shift_id: str | None = None) -> dict[str, Any] | None:
        target_id = shift_id
        if target_id is None:
            last = await self.get_last_report_shift()
            if last is None:
                return None
            target_id = str(last["id"])
        return await self.update_shift(target_id, report_seen=True)

    # ------------------------------------------------------------------ tasks

    async def add_task(
        self,
        *,
        project: str,
        prompt: str,
        source: str = "composer",
        source_ref: str | None = None,
        title: str | None = None,
        preferred_agent: str | None = None,
        preferred_model: str | None = None,
        assigned_agent: str | None = None,
        agent_mode: str = "agent",
        sandbox_policy: str = "workspace",
        auto_approve: bool = True,
        shift_id: str | None = None,
        fit_state: str = "fits",
        defer_reason: str | None = None,
        base_commit: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        await self.ensure_schema()
        if not isinstance(prompt, str) or not prompt.strip():
            raise NightValidationError("Task prompt cannot be empty.")
        valid_source = _validate_choice(source, TASK_SOURCES, "source")
        valid_mode, valid_policy = _validate_policy(agent_mode, sandbox_policy)
        valid_fit = _validate_choice(fit_state, FIT_STATES, "fit_state")
        if not isinstance(auto_approve, bool):
            raise NightValidationError("auto_approve must be a boolean.")

        canonical_project = await verify_git_project(project)
        values, sids = await self._scrub_values((canonical_project,), extra_values=extra_values)
        clean_prompt = _scrub_text_with(prompt.strip(), values, nets=self.nets, session_ids=sids)
        raw_title = title.strip() if isinstance(title, str) and title.strip() else title_for(clean_prompt)
        clean_title = (
            _scrub_text_with(raw_title, values, nets=self.nets, session_ids=sids)
            or title_for(clean_prompt)
        )
        clean_source_ref = _scrub_opt(source_ref, values, nets=self.nets, session_ids=sids)
        clean_defer = _scrub_opt(defer_reason, values, nets=self.nets, session_ids=sids)
        clean_defer, defer_json = i18n.saved_text(defer_reason, clean_defer)
        task_id = f"nt-{uuid.uuid4().hex[:12]}"
        now = utc_now()

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    resolved_shift_id = shift_id
                    if resolved_shift_id is None:
                        async with conn.execute(
                            "SELECT id FROM night_shifts WHERE state = 'draft' "
                            "ORDER BY updated_at DESC, rowid DESC LIMIT 1"
                        ) as cur:
                            draft = await cur.fetchone()
                        if draft is not None:
                            resolved_shift_id = str(draft[0])
                        else:
                            async with conn.execute(
                                "SELECT morning_hour, disk_floor_gb, only_when_idle FROM night_shifts "
                                "ORDER BY updated_at DESC, rowid DESC LIMIT 1"
                            ) as cur:
                                latest = await cur.fetchone()
                            morning_hour, disk_floor_gb, only_when_idle = _default_settings_from(latest)
                            resolved_shift_id = f"ns-{uuid.uuid4().hex[:12]}"
                            await conn.execute(
                                """
                                INSERT INTO night_shifts (
                                    id, state, morning_hour, disk_floor_gb, only_when_idle,
                                    started_at, ended_at, stop_reason, report_json, report_seen, updated_at
                                ) VALUES (?, 'draft', ?, ?, ?, NULL, NULL, NULL, NULL, 0, ?)
                                """,
                                (resolved_shift_id, morning_hour, disk_floor_gb, only_when_idle, now),
                            )
                    else:
                        async with conn.execute(
                            "SELECT 1 FROM night_shifts WHERE id = ?",
                            (resolved_shift_id,),
                        ) as cur:
                            if await cur.fetchone() is None:
                                raise NightNotFoundError(f"Night shift not found: {resolved_shift_id}")
                    async with conn.execute(
                        "SELECT COALESCE(MAX(position), 0) FROM night_tasks WHERE shift_id = ?",
                        (resolved_shift_id,),
                    ) as cur:
                        max_pos = int((await cur.fetchone())[0] or 0)
                    position = max_pos + 1
                    await conn.execute(
                        """
                        INSERT INTO night_tasks (
                            id, shift_id, project, title, prompt, source, source_ref,
                            preferred_agent, preferred_model, assigned_agent, agent_mode, sandbox_policy,
                            auto_approve, fit_state, defer_reason, defer_reason_json, position, state,
                            session_id, copy_path, base_commit, dispatch_msg_count,
                            run_started_at, pending_kind, pending_text, resumed_count,
                            outcome_reason, cost_usd, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued',
                                  NULL, NULL, ?, NULL, NULL, NULL, NULL, 0, NULL, NULL, ?, ?)
                        """,
                        (
                            task_id,
                            resolved_shift_id,
                            canonical_project,
                            clean_title,
                            clean_prompt,
                            valid_source,
                            clean_source_ref,
                            preferred_agent,
                            preferred_model,
                            assigned_agent,
                            valid_mode,
                            valid_policy,
                            int(auto_approve),
                            valid_fit,
                            clean_defer,
                            defer_json,
                            position,
                            base_commit,
                            now,
                            now,
                        ),
                    )
                    await conn.execute(
                        "UPDATE night_shifts SET updated_at = ? WHERE id = ?",
                        (now, resolved_shift_id),
                    )
                    async with conn.execute("SELECT * FROM night_tasks WHERE id = ?", (task_id,)) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    assert row is not None
                    return _task_from_row(row)
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def get_task(self, task_id: str) -> dict[str, Any] | None:
        await self.ensure_schema()
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute("SELECT * FROM night_tasks WHERE id = ?", (task_id,)) as cur:
                row = await cur.fetchone()
        return _task_from_row(row) if row is not None else None

    async def list_tasks(
        self,
        *,
        shift_id: str | None = None,
        states: Sequence[str] | None = None,
        include_terminal: bool = True,
    ) -> list[dict[str, Any]]:
        await self.ensure_schema()
        clauses: list[str] = []
        params: list[Any] = []
        if shift_id is not None:
            clauses.append("shift_id = ?")
            params.append(shift_id)
        if states is not None:
            valid_states = [_validate_choice(s, TASK_STATES, "task state") for s in states]
            if not valid_states:
                return []
            marks = ", ".join("?" for _ in valid_states)
            clauses.append(f"state IN ({marks})")
            params.extend(valid_states)
        elif not include_terminal:
            sorted_open = sorted(OPEN_TASK_STATES)
            marks = ", ".join("?" for _ in sorted_open)
            clauses.append(f"state IN ({marks})")
            params.extend(sorted_open)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                f"SELECT * FROM night_tasks {where} ORDER BY position ASC, created_at ASC, rowid ASC",
                params,
            ) as cur:
                return [_task_from_row(row) for row in await cur.fetchall()]

    async def remove_task(self, task_id: str) -> bool:
        await self.ensure_schema()
        now = utc_now()

        async def _op() -> bool:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT shift_id, state FROM night_tasks WHERE id = ?",
                        (task_id,),
                    ) as cur:
                        row = await cur.fetchone()
                    if row is None:
                        await conn.execute("ROLLBACK")
                        return False
                    if str(row["state"]) not in REORDERABLE_TASK_STATES:
                        raise NightConflictError(
                            f"Cannot remove night task in state {row['state']!r}."
                        )
                    shift_id = row["shift_id"]
                    await conn.execute("DELETE FROM night_tasks WHERE id = ?", (task_id,))
                    if shift_id is not None:
                        async with conn.execute(
                            """
                            SELECT id FROM night_tasks
                            WHERE shift_id = ?
                            ORDER BY position ASC, created_at ASC, rowid ASC
                            """,
                            (shift_id,),
                        ) as cur:
                            remaining = [str(r[0]) for r in await cur.fetchall()]
                        for pos, rid in enumerate(remaining, start=1):
                            await conn.execute(
                                "UPDATE night_tasks SET position = ?, updated_at = ? WHERE id = ?",
                                (pos, now, rid),
                            )
                        await conn.execute(
                            "UPDATE night_shifts SET updated_at = ? WHERE id = ?",
                            (now, shift_id),
                        )
                    await conn.execute("COMMIT")
                    return True
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def reorder_tasks(
        self,
        ids: Sequence[str],
        *,
        shift_id: str | None = None,
    ) -> list[dict[str, Any]]:
        await self.ensure_schema()
        ordered = list(ids)
        if len(ordered) != len(set(ordered)):
            raise NightValidationError("Reorder list contains duplicate task IDs.")
        target_shift_id = shift_id
        if target_shift_id is None:
            current = await self.get_current_shift()
            if current is None:
                if ordered:
                    raise NightValidationError("No active or draft shift exists to reorder.")
                return []
            target_shift_id = str(current["id"])
        now = utc_now()

        async def _op() -> list[dict[str, Any]]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    marks = ", ".join("?" for _ in REORDERABLE_TASK_STATES)
                    async with conn.execute(
                        f"""
                        SELECT id FROM night_tasks
                        WHERE shift_id = ? AND state IN ({marks})
                        """,
                        [target_shift_id, *sorted(REORDERABLE_TASK_STATES)],
                    ) as cur:
                        existing = {str(r[0]) for r in await cur.fetchall()}
                    if set(ordered) != existing:
                        raise NightValidationError(
                            "Reorder IDs must match the exact queued tasks in this shift."
                        )
                    async with conn.execute(
                        f"""
                        SELECT COALESCE(MAX(position), 0) FROM night_tasks
                        WHERE shift_id = ? AND state NOT IN ({marks})
                        """,
                        [target_shift_id, *sorted(REORDERABLE_TASK_STATES)],
                    ) as cur:
                        offset = int((await cur.fetchone())[0] or 0)
                    for pos, tid in enumerate(ordered, start=offset + 1):
                        await conn.execute(
                            "UPDATE night_tasks SET position = ?, updated_at = ? WHERE id = ?",
                            (pos, now, tid),
                        )
                    await conn.execute(
                        "UPDATE night_shifts SET updated_at = ? WHERE id = ?",
                        (now, target_shift_id),
                    )
                    async with conn.execute(
                        """
                        SELECT * FROM night_tasks
                        WHERE shift_id = ?
                        ORDER BY position ASC, created_at ASC, rowid ASC
                        """,
                        (target_shift_id,),
                    ) as cur:
                        rows = [_task_from_row(r) for r in await cur.fetchall()]
                    await conn.execute("COMMIT")
                    return rows
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def update_task(
        self,
        task_id: str,
        *,
        extra_values: Values | None = None,
        **updates: Any,
    ) -> dict[str, Any] | None:
        await self.ensure_schema()
        allowed = {
            "shift_id",
            "title",
            "prompt",
            "source",
            "source_ref",
            "preferred_agent",
            "assigned_agent",
            "agent_mode",
            "sandbox_policy",
            "auto_approve",
            "fit_state",
            "defer_reason",
            "position",
            "state",
            "session_id",
            "copy_path",
            "base_commit",
            "dispatch_msg_count",
            "run_started_at",
            "pending_kind",
            "pending_text",
            "resumed_count",
            "outcome_reason",
            "cost_usd",
        }
        existing = await self.get_task(task_id)
        if existing is None:
            return None

        not_null = {
            "title",
            "prompt",
            "source",
            "agent_mode",
            "sandbox_policy",
            "auto_approve",
            "fit_state",
            "position",
            "state",
            "resumed_count",
        }
        text_fields = {"title", "prompt", "source_ref", "defer_reason", "pending_text", "outcome_reason"}
        fields: dict[str, Any] = {}
        for key, value in updates.items():
            if key not in allowed:
                raise NightValidationError(f"Unknown night_tasks field: {key!r}")
            if value is None and key in not_null:
                raise NightValidationError(f"{key} cannot be null.")
            if key == "source" and value is not None:
                fields[key] = _validate_choice(value, TASK_SOURCES, "source")
            elif key == "state" and value is not None:
                fields[key] = _validate_choice(value, TASK_STATES, "task state")
            elif key == "fit_state" and value is not None:
                fields[key] = _validate_choice(value, FIT_STATES, "fit_state")
            elif key == "agent_mode" and value is not None:
                fields[key] = _validate_choice(value, ALLOWED_AGENT_MODES, "agent_mode")
            elif key == "sandbox_policy" and value is not None:
                _, policy = _validate_policy(str(existing["agent_mode"]), value)
                fields[key] = policy
            elif key == "pending_kind" and value is not None:
                fields[key] = _validate_choice(value, PENDING_KINDS, "pending_kind")
            elif key == "auto_approve" and value is not None:
                if not isinstance(value, bool):
                    raise NightValidationError("auto_approve must be a boolean.")
                fields[key] = int(value)
            elif key in ("position", "resumed_count", "dispatch_msg_count") and value is not None:
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise NightValidationError(f"{key} must be a non-negative integer.")
                fields[key] = value
            elif key == "cost_usd" and value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                    raise NightValidationError("cost_usd must be a non-negative finite number.")
                fields[key] = float(value)
            else:
                fields[key] = value

        if not fields:
            return existing

        if any(key in text_fields and fields[key] is not None for key in fields):
            copy_path = fields.get("copy_path", existing.get("copy_path"))
            session_id = fields.get("session_id", existing.get("session_id"))
            values, sids = await self._scrub_values(
                (copy_path, str(existing["project"])),
                extra_values=extra_values,
                session_id=str(session_id) if session_id else None,
            )
            for key in text_fields:
                if key in fields and fields[key] is not None:
                    fields[key] = _scrub_text_with(
                        str(fields[key]), values, nets=self.nets, session_ids=sids
                    )

        for key in ("outcome_reason", "defer_reason"):
            if key in fields:
                fields[key], fields[key + "_json"] = i18n.saved_text(updates[key], fields[key])

        fields["updated_at"] = utc_now()

        async def _op() -> dict[str, Any] | None:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    clause = ", ".join(f"{col} = ?" for col in fields)
                    cur = await conn.execute(
                        f"UPDATE night_tasks SET {clause} WHERE id = ?",
                        [*fields.values(), task_id],
                    )
                    if not cur.rowcount:
                        await conn.execute("ROLLBACK")
                        return None
                    async with conn.execute("SELECT * FROM night_tasks WHERE id = ?", (task_id,)) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    return _task_from_row(row) if row is not None else None
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def apply_plan(
        self,
        plan: Any,
        *,
        shift_id: str | None = None,
        extra_values: Values | None = None,
    ) -> list[dict[str, Any]]:
        """Persist planned agent picks, fit states, reasons, and non-colliding positions."""
        await self.ensure_schema()
        items = list(getattr(plan, "items", ()))
        if not items:
            return []

        ids = [str(item.id) for item in items]
        id_marks = ", ".join("?" for _ in ids)
        existing_meta: dict[str, tuple[str | None, str | None]] = {}
        async with self.db._connect() as conn:
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                f"SELECT id, copy_path, session_id FROM night_tasks WHERE id IN ({id_marks})",
                ids,
            ) as cur:
                for tid, copy_path, session_id in await cur.fetchall():
                    existing_meta[str(tid)] = (copy_path, session_id)

        recipes: dict[str, str | None] = {}
        prepared: list[tuple[str, str | None, str, str | None, int, int]] = []
        scrub_cache: dict[tuple[str, str | None, str | None], tuple[Values | None, tuple[str, ...]]] = {}
        for idx, item in enumerate(items):
            tid = str(item.id)
            project = str(item.project)
            copy_path, session_id = existing_meta.get(tid, (None, None))
            cache_key = (project, copy_path, session_id)
            if cache_key not in scrub_cache:
                scrub_cache[cache_key] = await self._scrub_values(
                    (copy_path, project),
                    extra_values=extra_values,
                    session_id=session_id,
                )
            values, sids = scrub_cache[cache_key]
            fit = _validate_choice(str(item.fit), FIT_STATES, "fit_state")
            reason = _scrub_opt(item.reason, values, nets=self.nets, session_ids=sids)
            reason, recipes[tid] = i18n.saved_text(item.reason, reason)
            prepared.append((tid, item.assigned_agent, fit, reason, int(item.position), idx))

        now = utc_now()

        async def _op() -> list[dict[str, Any]]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    marks = ", ".join("?" for _ in REORDERABLE_TASK_STATES)
                    grouped: dict[str | None, list[tuple[str, str | None, str, str | None, int, int]]] = {}
                    for entry in prepared:
                        tid = entry[0]
                        params: list[Any] = [tid, *sorted(REORDERABLE_TASK_STATES)]
                        shift_clause = ""
                        if shift_id is not None:
                            shift_clause = " AND shift_id = ?"
                            params.append(shift_id)
                        async with conn.execute(
                            f"SELECT shift_id FROM night_tasks WHERE id = ? AND state IN ({marks}){shift_clause}",
                            params,
                        ) as cur:
                            row = await cur.fetchone()
                        if row is not None:
                            grouped.setdefault(row[0], []).append(entry)

                    updated_ids: list[str] = []
                    for sid, entries in grouped.items():
                        entries.sort(key=lambda e: (e[4], e[5]))
                        group_ids = [e[0] for e in entries]
                        not_marks = ", ".join("?" for _ in group_ids)
                        if sid is None:
                            async with conn.execute(
                                f"SELECT COALESCE(MAX(position), 0) FROM night_tasks "
                                f"WHERE shift_id IS NULL AND id NOT IN ({not_marks})",
                                group_ids,
                            ) as cur:
                                offset = int((await cur.fetchone())[0] or 0)
                        else:
                            async with conn.execute(
                                f"SELECT COALESCE(MAX(position), 0) FROM night_tasks "
                                f"WHERE shift_id = ? AND id NOT IN ({not_marks})",
                                [sid, *group_ids],
                            ) as cur:
                                offset = int((await cur.fetchone())[0] or 0)
                        for pos, (tid, assigned, fit, reason, _plan_pos, _idx) in enumerate(
                            entries, start=offset + 1
                        ):
                            cur = await conn.execute(
                                """
                                UPDATE night_tasks
                                SET assigned_agent = ?, fit_state = ?, defer_reason = ?, defer_reason_json = ?,
                                    position = ?, updated_at = ?
                                WHERE id = ?
                                """,
                                (assigned, fit, reason, recipes[tid], pos, now, tid),
                            )
                            if cur.rowcount:
                                updated_ids.append(tid)
                        if sid is not None and entries:
                            await conn.execute(
                                "UPDATE night_shifts SET updated_at = ? WHERE id = ?",
                                (now, sid),
                            )
                    if not updated_ids:
                        await conn.execute("COMMIT")
                        return []
                    out_marks = ", ".join("?" for _ in updated_ids)
                    async with conn.execute(
                        f"SELECT * FROM night_tasks WHERE id IN ({out_marks}) ORDER BY position ASC, rowid ASC",
                        updated_ids,
                    ) as cur:
                        rows = [_task_from_row(r) for r in await cur.fetchall()]
                    await conn.execute("COMMIT")
                    return rows
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    # ------------------------------------------------------------------ rules_store journal adapter

    async def start_task_run(
        self,
        task_id: str,
        *,
        run_id: str | None = None,
        state: str = "session_created",
        slot_key: str | None = None,
        session_id: str | None = None,
        copy_path: str | None = None,
        summary: str | None = None,
        started_at: str | None = None,
        detail_json: Mapping[str, Any] | list[Any] | str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        """Atomically create a `night` run, advance `night_tasks`, and write the opening journal event."""
        task = await self.get_task(task_id)
        if task is None:
            raise NightNotFoundError(f"Night task not found: {task_id}")
        valid_state = _validate_choice(state, TASK_STATES, "task state")
        rid = run_id or uuid.uuid4().hex
        stamp = started_at or utc_now()
        values, sids = await self._scrub_values(
            (copy_path or task.get("copy_path"), str(task["project"])),
            extra_values=extra_values,
            session_id=session_id or task.get("session_id"),
        )
        clean_summary = _scrub_opt(summary, values, nets=self.nets, session_ids=sids)
        clean_summary, label = i18n.saved_text(summary, clean_summary)
        detail: Mapping[str, Any] | list[Any] | str = (
            detail_json
            if detail_json is not None
            else {
                "shift_id": task.get("shift_id"),
                "session_id": session_id,
                "state": valid_state,
            }
        )
        clean_detail = _serialize_scrubbed_json(detail, values, nets=self.nets, session_ids=sids)

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT state FROM night_tasks WHERE id = ?",
                        (task_id,),
                    ) as cur:
                        task_row = await cur.fetchone()
                    if task_row is None:
                        raise NightNotFoundError(f"Night task not found: {task_id}")
                    current_state = str(task_row[0])
                    if valid_state == "session_created" and current_state not in (
                        "queued",
                        "waiting",
                        "session_created",
                    ):
                        raise NightConflictError(
                            f"Cannot start night run from task state {current_state!r}."
                        )
                    if current_state in TERMINAL_TASK_STATES:
                        raise NightConflictError(
                            f"Cannot start night run for terminal task in state {current_state!r}."
                        )
                    await conn.execute(
                        """
                        INSERT INTO rule_runs (
                            run_id, owner_kind, owner_id, rule_id, trigger_kind, slot_key,
                            session_id, copy_path, state, has_result, summary, summary_json, tokens_used,
                            started_at, ended_at
                        ) VALUES (?, ?, ?, NULL, 'night', ?, ?, ?, ?, 0, ?, ?, 0, ?, NULL)
                        """,
                        (
                            rid,
                            OWNER_KIND_NIGHT,
                            task_id,
                            slot_key,
                            session_id,
                            copy_path,
                            valid_state,
                            clean_summary,
                            label,
                            stamp,
                        ),
                    )
                    await conn.execute(
                        """
                        UPDATE night_tasks
                        SET state = ?,
                            session_id = COALESCE(?, session_id),
                            copy_path = COALESCE(?, copy_path),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (valid_state, session_id, copy_path, stamp, task_id),
                    )
                    await _insert_journal_event_conn(
                        conn,
                        run_id=rid,
                        owner_id=task_id,
                        event_kind=valid_state,
                        source=detail,
                        detail_json=clean_detail,
                        created_at=stamp,
                    )
                    async with conn.execute("SELECT * FROM rule_runs WHERE run_id = ?", (rid,)) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    assert row is not None
                    return _history(row)
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def mark_dispatching(
        self,
        task_id: str,
        *,
        run_id: str,
        session_id: str,
        copy_path: str | None = None,
        step_run_id: str | None = None,
        started_at: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        """Atomically snapshot `dispatch_msg_count` and advance task, run, and journal to `dispatching`."""
        task = await self.get_task(task_id)
        if task is None:
            raise NightNotFoundError(f"Night task not found: {task_id}")
        stamp = started_at or utc_now()
        values, sids = await self._scrub_values(
            (copy_path or task.get("copy_path"), str(task["project"])),
            extra_values=extra_values,
            session_id=session_id,
        )

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT state FROM night_tasks WHERE id = ?",
                        (task_id,),
                    ) as cur:
                        task_row = await cur.fetchone()
                    if task_row is None:
                        raise NightNotFoundError(f"Night task not found: {task_id}")
                    task_state = str(task_row[0])
                    if task_state != "session_created":
                        raise NightConflictError(
                            f"Cannot mark night task dispatching from state {task_state!r}."
                        )
                    run = await _verify_run_conn(conn, run_id, task_id)
                    if str(run.get("state")) != "session_created":
                        raise NightConflictError(
                            f"Cannot mark night run dispatching from state {run.get('state')!r}."
                        )
                    if step_run_id is not None:
                        await _verify_step_conn(conn, step_run_id, task_id, run_id=run_id)
                    async with conn.execute(
                        "SELECT COUNT(*) FROM messages WHERE session_id = ?",
                        (session_id,),
                    ) as cur:
                        msg_count = int((await cur.fetchone())[0] or 0)
                    cur = await conn.execute(
                        """
                        UPDATE night_tasks
                        SET state = 'dispatching', session_id = ?,
                            copy_path = COALESCE(?, copy_path),
                            dispatch_msg_count = ?, run_started_at = ?, updated_at = ?
                        WHERE id = ? AND state = 'session_created'
                        """,
                        (session_id, copy_path, msg_count, stamp, stamp, task_id),
                    )
                    if not cur.rowcount:
                        raise NightConflictError("Night task left session_created before dispatching.")
                    run_cur = await conn.execute(
                        """
                        UPDATE rule_runs
                        SET session_id = ?, copy_path = COALESCE(?, copy_path), state = 'dispatching'
                        WHERE run_id = ? AND owner_kind = ? AND owner_id = ? AND state = 'session_created'
                        """,
                        (session_id, copy_path, run_id, OWNER_KIND_NIGHT, task_id),
                    )
                    if not run_cur.rowcount:
                        raise NightConflictError("Night run left session_created before dispatching.")
                    clean_detail = _serialize_scrubbed_json(
                        {
                            "session_id": session_id,
                            "dispatch_msg_count": msg_count,
                            "run_started_at": stamp,
                        },
                        values,
                        nets=self.nets,
                        session_ids=sids,
                    )
                    await _insert_journal_event_conn(
                        conn,
                        run_id=run_id,
                        owner_id=task_id,
                        step_run_id=step_run_id,
                        event_kind="dispatching",
                        detail_json=clean_detail,
                        created_at=stamp,
                    )
                    async with conn.execute("SELECT * FROM night_tasks WHERE id = ?", (task_id,)) as cur:
                        updated = await cur.fetchone()
                    await conn.execute("COMMIT")
                    assert updated is not None
                    return _task_from_row(updated)
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def update_task_run(
        self,
        run_id: str,
        *,
        task_id: str,
        state: str | None = None,
        session_id: str | None = None,
        copy_path: str | None = None,
        has_result: bool | None = None,
        summary: str | None = None,
        tokens_used: int | None = None,
        ended_at: str | None = None,
        event_kind: str | None = None,
        detail_json: Mapping[str, Any] | list[Any] | str | None = None,
        step_run_id: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        task = await self.get_task(task_id)
        if task is None:
            raise NightNotFoundError(f"Night task not found: {task_id}")
        updates: dict[str, Any] = {}
        if state is not None:
            updates["state"] = _validate_choice(state, TASK_STATES, "task state")
        if session_id is not None:
            updates["session_id"] = session_id
        if copy_path is not None:
            updates["copy_path"] = copy_path
        if has_result is not None:
            updates["has_result"] = int(bool(has_result))
        if tokens_used is not None:
            updates["tokens_used"] = int(tokens_used)
        if ended_at is not None:
            updates["ended_at"] = ended_at

        values, sids = await self._scrub_values(
            (copy_path or task.get("copy_path"), str(task["project"])),
            extra_values=extra_values,
            session_id=session_id or task.get("session_id"),
        )
        if summary is not None:
            clean = _scrub_opt(summary, values, nets=self.nets, session_ids=sids)
            updates["summary"], updates["summary_json"] = i18n.saved_text(summary, clean)
        kind = event_kind or updates.get("state") or ("run_updated" if detail_json is not None else None)
        stamp = utc_now()

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await _verify_run_conn(conn, run_id, task_id)
                    if step_run_id is not None:
                        await _verify_step_conn(conn, step_run_id, task_id, run_id=run_id)
                    if updates:
                        set_clause = ", ".join(f"{col} = ?" for col in updates)
                        await conn.execute(
                            f"UPDATE rule_runs SET {set_clause} WHERE run_id = ?",
                            [*updates.values(), run_id],
                        )
                    async with conn.execute("SELECT * FROM rule_runs WHERE run_id = ?", (run_id,)) as cur:
                        row = await cur.fetchone()
                    assert row is not None
                    updated = _history(row)
                    if kind is not None:
                        payload = (
                            detail_json
                            if detail_json is not None
                            else {"state": updated["state"], "summary": updated.get("summary")}
                        )
                        clean_detail = _serialize_scrubbed_json(
                            payload, values, nets=self.nets, session_ids=sids
                        )
                        await _insert_journal_event_conn(
                            conn,
                            run_id=run_id,
                            owner_id=task_id,
                            step_run_id=step_run_id,
                            event_kind=kind,
                            source=payload,
                            detail_json=clean_detail,
                            created_at=stamp,
                        )
                    await conn.execute("COMMIT")
                    return updated
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def begin_task_step(
        self,
        run_id: str,
        *,
        task_id: str,
        step_id: str,
        attempt: int = 1,
        kind: str = "agent",
        effect: str = "local_copy",
        state: str = "running",
        checkpoint_ref: str | None = None,
        payload_sha256: str | None = None,
        started_at: str | None = None,
        detail_json: Mapping[str, Any] | list[Any] | str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        task = await self.get_task(task_id)
        if task is None:
            raise NightNotFoundError(f"Night task not found: {task_id}")
        if effect not in STEP_EFFECTS:
            raise NightValidationError(f"Unsupported step effect: {effect!r}")
        if not isinstance(kind, str) or not kind:
            raise NightValidationError("Step kind cannot be empty.")
        step_run_id = uuid.uuid4().hex
        idem_key = step_idempotency_key(run_id, step_id, attempt)
        stamp = started_at or utc_now()
        values, sids = await self._scrub_values(
            (task.get("copy_path"), str(task["project"])),
            extra_values=extra_values,
            session_id=task.get("session_id"),
        )
        clean_detail = _serialize_scrubbed_json(
            detail_json if detail_json is not None else {"step_id": step_id, "state": state},
            values,
            nets=self.nets,
            session_ids=sids,
        )

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    await _verify_run_conn(conn, run_id, task_id)
                    await conn.execute(
                        """
                        INSERT INTO rule_step_runs (
                            step_run_id, run_id, owner_kind, owner_id, step_id, attempt,
                            idempotency_key, kind, effect, state, side_effect_done,
                            checkpoint_ref, payload_sha256, result_json, error, started_at, ended_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, NULL, NULL, ?, NULL)
                        """,
                        (
                            step_run_id,
                            run_id,
                            OWNER_KIND_NIGHT,
                            task_id,
                            step_id,
                            attempt,
                            idem_key,
                            kind,
                            effect,
                            state,
                            checkpoint_ref,
                            payload_sha256,
                            stamp,
                        ),
                    )
                    await _insert_journal_event_conn(
                        conn,
                        run_id=run_id,
                        owner_id=task_id,
                        step_run_id=step_run_id,
                        event_kind="step_started",
                        source=detail_json,
                        detail_json=clean_detail,
                        created_at=stamp,
                    )
                    async with conn.execute(
                        "SELECT * FROM rule_step_runs WHERE step_run_id = ?",
                        (step_run_id,),
                    ) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    assert row is not None
                    return _history(row)
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def update_task_step(
        self,
        step_run_id: str,
        *,
        task_id: str,
        state: str | None = None,
        side_effect_done: bool | None = None,
        checkpoint_ref: str | None = None,
        payload_sha256: str | None = None,
        result_json: Mapping[str, Any] | list[Any] | str | None = None,
        error: str | None = None,
        started_at: str | None = None,
        ended_at: str | None = None,
        event_kind: str | None = None,
        detail_json: Mapping[str, Any] | list[Any] | str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        task = await self.get_task(task_id)
        if task is None:
            raise NightNotFoundError(f"Night task not found: {task_id}")
        updates: dict[str, Any] = {}
        if state is not None:
            updates["state"] = state
        if side_effect_done is not None:
            updates["side_effect_done"] = int(bool(side_effect_done))
        if checkpoint_ref is not None:
            updates["checkpoint_ref"] = checkpoint_ref
        if payload_sha256 is not None:
            updates["payload_sha256"] = payload_sha256
        if started_at is not None:
            updates["started_at"] = started_at
        if ended_at is not None:
            updates["ended_at"] = ended_at

        values, sids = await self._scrub_values(
            (task.get("copy_path"), str(task["project"])),
            extra_values=extra_values,
            session_id=task.get("session_id"),
        )
        if result_json is not None:
            scrubbed_result = _serialize_scrubbed_json(
                result_json, values, nets=self.nets, session_ids=sids
            )
            updates["result_json"] = _cap_result_json(scrubbed_result)
        if error is not None:
            clean = _scrub_opt(error, values, nets=self.nets, session_ids=sids)
            updates["error"], updates["error_json"] = i18n.saved_text(error, clean)
        stamp = utc_now()

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    existing_step = await _verify_step_conn(conn, step_run_id, task_id)
                    if updates:
                        set_clause = ", ".join(f"{col} = ?" for col in updates)
                        await conn.execute(
                            f"UPDATE rule_step_runs SET {set_clause} WHERE step_run_id = ?",
                            [*updates.values(), step_run_id],
                        )
                    async with conn.execute(
                        "SELECT * FROM rule_step_runs WHERE step_run_id = ?",
                        (step_run_id,),
                    ) as cur:
                        row = await cur.fetchone()
                    assert row is not None
                    updated = _history(row)
                    if event_kind is not None or state is not None or error is not None:
                        payload = (
                            detail_json
                            if detail_json is not None
                            else {
                                "step_id": existing_step["step_id"],
                                "state": updated["state"],
                                "error": updated.get("error"),
                            }
                        )
                        clean_detail = _serialize_scrubbed_json(
                            payload, values, nets=self.nets, session_ids=sids
                        )
                        await _insert_journal_event_conn(
                            conn,
                            run_id=str(existing_step["run_id"]),
                            owner_id=task_id,
                            step_run_id=step_run_id,
                            event_kind=event_kind or "step_updated",
                            source=payload,
                            detail_json=clean_detail,
                            created_at=stamp,
                        )
                    await conn.execute("COMMIT")
                    return updated
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self._run_write(_op)

    async def record_journal_event(
        self,
        *,
        run_id: str,
        task_id: str,
        event_kind: str,
        step_run_id: str | None = None,
        detail_json: Mapping[str, Any] | list[Any] | str | None = None,
        created_at: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        task = await self.get_task(task_id)
        if task is None:
            raise NightNotFoundError(f"Night task not found: {task_id}")
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            await _verify_run_conn(conn, run_id, task_id)
            if step_run_id is not None:
                await _verify_step_conn(conn, step_run_id, task_id, run_id=run_id)
        values, sids = await self._scrub_values(
            (task.get("copy_path"), str(task["project"])),
            extra_values=extra_values,
            session_id=task.get("session_id"),
        )
        clean_detail = _serialize_scrubbed_json(
            detail_json, values, nets=self.nets, session_ids=sids
        )
        # Keep only labels whose entire text survived the session scrub.
        event: Any = clean_detail
        if isinstance(detail_json, Mapping) and clean_detail:
            event = json.loads(clean_detail)
            for key in ("reason", "summary", "error", "last_error"):
                if i18n.recipe(detail_json.get(key), event.get(key)):
                    event[key] = detail_json[key]
        try:
            return await self.rules_store.append_journal_event(
                run_id=run_id,
                owner_kind=OWNER_KIND_NIGHT,
                owner_id=task_id,
                step_run_id=step_run_id,
                event_kind=event_kind,
                detail_json=event,
                created_at=created_at,
                extra_values=values,
            )
        except BaseException as exc:
            if is_enospc_error(exc):
                with suppress(OSError, sqlite3.OperationalError, NightStoreError):
                    await self.rules_store.set_globals(disk_paused=True)
            raise

    async def list_journal_events(
        self,
        *,
        run_id: str | None = None,
        task_id: str | None = None,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        return await self.rules_store.list_journal_events(
            run_id=run_id,
            owner_kind=OWNER_KIND_NIGHT,
            owner_id=task_id,
            after_seq=after_seq,
            limit=limit,
        )

    async def load_open_runs(self) -> list[dict[str, Any]]:
        """Read open night runs through `rules_store.load_open_runs(owner_kind="night")`."""
        return await self.rules_store.load_open_runs(OWNER_KIND_NIGHT)

    # ------------------------------------------------------------------ ENOSPC via rule_globals

    async def get_disk_paused(self) -> bool:
        state = await self.rules_store.get_globals()
        return bool(state.get("disk_paused"))

    async def set_disk_paused(
        self,
        paused: bool,
        *,
        run_id: str | None = None,
        task_id: str | None = None,
        reason: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        if not isinstance(paused, bool):
            raise NightValidationError("paused must be a boolean.")
        state = await self.rules_store.set_globals(disk_paused=paused)
        if run_id is not None and task_id is not None:
            await self.record_journal_event(
                run_id=run_id,
                task_id=task_id,
                event_kind="disk_paused" if paused else "disk_resumed",
                detail_json={"disk_paused": paused, "reason": reason},
                extra_values=extra_values,
            )
        return state

    async def record_disk_full(
        self,
        exc: BaseException | str | None = None,
        *,
        run_id: str | None = None,
        task_id: str | None = None,
        reason: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        detail = reason
        if detail is None and exc is not None:
            detail = str(exc)
        return await self.set_disk_paused(
            True,
            run_id=run_id,
            task_id=task_id,
            reason=detail,
            extra_values=extra_values,
        )
