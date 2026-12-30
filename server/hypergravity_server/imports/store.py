"""SQLite store, FTS5 search, and project-scoped `.env` scrubbing for imported conversations."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import sys
import time
import unicodedata
import uuid
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..db import Database, utc_now
from ..files import text as texts
from ..files.hiding import Values, looks_like_env, without_secrets
from ..files.net import get_global_values
from ..files.where import LARGEST, files_with_keys
from ..git_run import GitProblem
from ..git_work import TOOL_FOLDERS, make_copy, remove_copy
from ..models import SessionSummary
from . import ALLOWED_SOURCES, ConversationRecord, SourceScan, scan_all_sources
from ..platform import at, is_elsewhere
from .readers import SUMMARY_MAX_CHARS

logger = logging.getLogger(__name__)

_LOCAL_AGENT = "local"
# macOS asks the person before anything looks in there. Nobody else does, and on Windows many projects are in Documents.
_BLOCKED_TCC_NAMES = ("Desktop", "Documents", "Downloads") if sys.platform == "darwin" else ()
_VOLUMES_ROOTS = ("/Volumes", "/System/Volumes/Data/Volumes") if sys.platform == "darwin" else ()
_ENV_SCAN_TIMEOUT_S = 1.5
_NON_GIT_WALK_LIMIT = 5_000
_NON_GIT_MAX_DEPTH = 4
_MAX_ENV_FILES = 60
_MAX_DIR_MARKS = 512
_MAX_PROJECT_CACHE = 256
_TIMEOUT_BACKOFF_S = 30.0
_INCOMPLETE_RECHECK_S = 5.0
_MAX_TERMS = 16
_MAX_QUERY_LEN = 500
_MAX_FILTER_BATCHES = 10
_ALNUM_RUN = re.compile(r"[^\W_]+")

_SCAN_KEY_AT = "scanned_at"
_SCAN_KEY_ERRORS = "source_errors_json"


class ImportNotFound(LookupError):
    """The requested import ID is not present in the local index."""


class ImportFileMissing(FileNotFoundError):
    """The original external transcript is missing or no longer a regular file."""

    def __init__(self, *, can_start_with_summary: bool) -> None:
        super().__init__("Source file is missing.")
        self.can_start_with_summary = can_start_with_summary


class ImportWorkspaceError(ValueError):
    """The requested workspace folder cannot be used."""


class ImportScanRunning(RuntimeError):
    """Another scan is already running."""


@dataclass
class ContinueResult:
    session: SessionSummary
    already_existed: bool
    resume_kind: str
    imported_from: str


@dataclass
class _ProjectEntry:
    root: str
    values: Values = field(default_factory=Values)
    file_marks: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    dir_marks: dict[str, tuple[int, int]] = field(default_factory=dict)
    dirs_complete: bool = False
    checked_at: float = 0.0
    retry_after: float = 0.0
    combined: Values | None = None
    shared_mark: tuple[int, int] | None = None


def make_import_id(source: str, source_id: str) -> str:
    """Derive a stable ID from `(source, source_id)`."""
    digest = hashlib.sha256(f"{source}:{source_id}".encode("utf-8")).hexdigest()[:16]
    return f"imp_{digest}"


def _trim_words(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return "…"[:limit]
    cut = text[: limit - 1]
    if text[limit - 1].isspace():
        short = cut.rstrip()
    elif " " in cut:
        short = cut.rsplit(None, 1)[0]
    else:
        short = cut
    return short.rstrip(" ,;:") + "…"


def _norm_for_compare(path: str) -> str:
    norm = unicodedata.normalize("NFC", path)
    if sys.platform == "win32":
        return os.path.normcase(norm).casefold()
    return norm.casefold() if sys.platform == "darwin" else norm


def _is_same_or_inside(path: str, base: str) -> bool:
    left = _norm_for_compare(path)
    right = _norm_for_compare(base).rstrip(os.sep) or os.sep
    if right == os.sep:
        return left == os.sep
    return left == right or left.startswith(right + os.sep)


def _is_volume_path(path: str) -> bool:
    norm = os.path.normpath(path)
    if sys.platform == "win32":
        # A share of another computer, which can keep us waiting for long.
        return norm.startswith("\\\\") and not norm.startswith("\\\\?\\")
    return any(_is_same_or_inside(norm, root) for root in _VOLUMES_ROOTS)


def _tcc_roots(*homes: Path) -> tuple[str, ...]:
    roots: list[str] = []
    seen_homes: set[str] = set()
    for home in homes:
        for base in (os.path.abspath(home), os.path.realpath(home)):
            key = _norm_for_compare(base)
            if key in seen_homes:
                continue
            seen_homes.add(key)
            for name in _BLOCKED_TCC_NAMES:
                roots.append(os.path.join(base, name))
    return tuple(roots)


def _is_preblocked_path(path: str, tcc_roots: tuple[str, ...]) -> bool:
    """Pure-string check for `/Volumes/*` and TCC folders without touching the filesystem."""
    if not path or "\0" in path or not os.path.isabs(path):
        return True
    if _is_volume_path(path):
        return True
    norm = os.path.normpath(path)
    return any(_is_same_or_inside(norm, blocked) for blocked in tcc_roots)


def _is_blocked_root(path: str, tcc_roots: tuple[str, ...]) -> bool:
    """Reject `/Volumes/*` and TCC folders before touching the filesystem when possible."""
    if _is_preblocked_path(path, tcc_roots):
        return True
    norm = os.path.normpath(path)
    try:
        real = os.path.realpath(norm)
    except OSError:
        return True
    if _is_volume_path(real):
        return True
    return any(_is_same_or_inside(real, blocked) for blocked in tcc_roots)


def _same_dir(left: str, right: str) -> bool:
    if not left or not right or _is_volume_path(left) or _is_volume_path(right):
        return False
    try:
        return _norm_for_compare(os.path.realpath(left)) == _norm_for_compare(os.path.realpath(right))
    except OSError:
        return False


def _find_git_root(
    real_root: str,
    norm_homes: frozenset[str],
    tcc_roots: tuple[str, ...],
) -> str | None:
    """Find the enclosing Git root without crossing `~`, `/`, TCC, or `/Volumes/*`."""
    current = real_root
    while True:
        if _norm_for_compare(current) in norm_homes:
            return None
        if _is_blocked_root(current, tcc_roots):
            return None
        if os.path.lexists(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def _resolve_project_root(
    project: str,
    norm_homes: frozenset[str],
    tcc_roots: tuple[str, ...],
) -> tuple[str, str] | None:
    """Resolve `project` to `(scan_root, kind)` off the event loop, or `None` if blocked/missing."""
    if not project or _is_blocked_root(project, tcc_roots):
        return None
    try:
        real = os.path.realpath(project)
    except OSError:
        return None
    if not os.path.isdir(real):
        return None
    if _norm_for_compare(real) in norm_homes:
        return real, "home"
    git_root = _find_git_root(real, norm_homes, tcc_roots)
    if git_root is not None:
        return git_root, "git"
    return real, "non_git"


def _resolve_projects_batch(
    projects: list[str],
    norm_homes: frozenset[str],
    tcc_roots: tuple[str, ...],
) -> dict[str, tuple[str, str] | None]:
    return {
        project: _resolve_project_root(project, norm_homes, tcc_roots)
        for project in projects
    }


def _is_same_or_inside_resolved(
    project: str,
    scan_root: str,
    tcc_roots: tuple[str, ...],
    seen: dict[str, bool],
) -> bool:
    cached = seen.get(project)
    if cached is not None:
        return cached
    if not project or _is_preblocked_path(project, tcc_roots):
        seen[project] = False
        return False
    if _is_same_or_inside(project, scan_root):
        seen[project] = True
        return True
    try:
        real = os.path.realpath(project)
    except OSError:
        seen[project] = False
        return False
    matched = not _is_blocked_root(real, tcc_roots) and _is_same_or_inside(real, scan_root)
    seen[project] = matched
    return matched


def _file_uri(path: str) -> str:
    if not path:
        return ""
    if path.startswith("file://"):
        return path
    if os.path.isabs(path):
        try:
            return Path(path).as_uri()
        except ValueError:
            pass
    return path


def _snapshot_shared(shared: Values | None) -> tuple[tuple[int, int] | None, dict[str, str]]:
    if shared is None:
        return None, {}
    if hasattr(shared, "snapshot_with_version"):
        version, entries = shared.snapshot_with_version()
        return (id(shared), version), entries
    version = getattr(shared, "version", None)
    entries = dict(shared._names)
    return (id(shared), version if version is not None else len(entries)), entries


def _merge_into_values(target: Values, entries: Mapping[str, str]) -> bool:
    if not entries:
        return False
    before = len(target._names)
    for piece, name in entries.items():
        target._names.setdefault(piece, name)
    if len(target._names) > before:
        target._longest_first = sorted(target._names, key=len, reverse=True)
        return True
    return False


def _apply_values(values: Values | None, text: str) -> str:
    if not text or values is None or not values._names:
        return text
    return values.out_of(text)


def _scrub_text(values: Values | None, text: str) -> str:
    if not text:
        return text
    return without_secrets(_apply_values(values, text))


def _is_entry_stale(entry: _ProjectEntry, now: float) -> bool:
    if not entry.dirs_complete and now - entry.checked_at >= _INCOMPLETE_RECHECK_S:
        return True
    for path, mark in entry.file_marks.items():
        try:
            info = os.stat(path)
        except OSError:
            return True
        if (info.st_mtime_ns, info.st_size, info.st_ino) != mark:
            return True
    for folder, mark in entry.dir_marks.items():
        try:
            info = os.stat(folder)
        except OSError:
            return True
        if (info.st_mtime_ns, info.st_ino) != mark:
            return True
    return False


def _record_dir_mark(marks: dict[str, tuple[int, int]], folder: str) -> None:
    if folder in marks or len(marks) >= _MAX_DIR_MARKS:
        return
    try:
        info = os.stat(folder)
    except OSError:
        return
    marks[folder] = (info.st_mtime_ns, info.st_ino)


def _scan_dir_marks(
    root: str,
    file_marks: dict[str, tuple[int, int, int]],
    tcc_roots: tuple[str, ...],
    deadline: float,
) -> tuple[dict[str, tuple[int, int]], bool]:
    marks: dict[str, tuple[int, int]] = {}
    complete = True
    _record_dir_mark(marks, root)
    for path in file_marks:
        _record_dir_mark(marks, os.path.dirname(path))
    stack = [root]
    while stack:
        if len(marks) >= _MAX_DIR_MARKS or time.monotonic() >= deadline:
            complete = False
            break
        folder = stack.pop()
        try:
            with at.scandir(folder) as entries:
                for entry in entries:
                    if len(marks) >= _MAX_DIR_MARKS or time.monotonic() >= deadline:
                        complete = False
                        break
                    if entry.name in TOOL_FOLDERS or entry.name == ".git":
                        continue
                    try:
                        if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if _is_blocked_root(entry.path, tcc_roots):
                        complete = False
                        continue
                    _record_dir_mark(marks, entry.path)
                    stack.append(entry.path)
        except OSError:
            continue
    return marks, complete


def _scan_home_env_files(
    root: str,
    previous_marks: dict[str, tuple[int, int, int]],
    tcc_roots: tuple[str, ...],
) -> tuple[dict[str, tuple[int, int, int]], list[tuple[str, str]], dict[str, tuple[int, int]], bool]:
    rel_paths: list[str] = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if len(rel_paths) >= _MAX_ENV_FILES:
                    break
                if looks_like_env(entry.name):
                    rel_paths.append(entry.name)
    except OSError:
        return {}, [], {}, True
    marks: dict[str, tuple[int, int]] = {}
    _record_dir_mark(marks, root)
    new_marks, changed = _load_changed_files(root, rel_paths, previous_marks, tcc_roots)
    return new_marks, changed, marks, True


def _walk_non_git_env_files(
    root: str,
    tcc_roots: tuple[str, ...],
    deadline: float,
) -> tuple[list[str], dict[str, tuple[int, int]], bool]:
    found: list[str] = []
    marks: dict[str, tuple[int, int]] = {}
    seen = 0
    complete = True
    stack: list[tuple[str, int]] = [(root, 0)]
    _record_dir_mark(marks, root)

    while stack:
        if seen >= _NON_GIT_WALK_LIMIT or time.monotonic() >= deadline:
            complete = False
            break
        folder, depth = stack.pop()
        try:
            with at.scandir(folder) as entries:
                items = sorted(entries, key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in items:
            seen += 1
            if seen > _NON_GIT_WALK_LIMIT or time.monotonic() >= deadline:
                complete = False
                break
            name = entry.name
            if name in TOOL_FOLDERS or name == ".git" or name == ".DS_Store":
                continue
            try:
                if entry.is_symlink():
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if depth >= _NON_GIT_MAX_DEPTH:
                    complete = False
                    continue
                if _is_blocked_root(entry.path, tcc_roots):
                    complete = False
                    continue
                _record_dir_mark(marks, entry.path)
                stack.append((entry.path, depth + 1))
                continue
            rel = os.path.relpath(entry.path, root)
            if looks_like_env(rel) and len(found) < _MAX_ENV_FILES:
                found.append(rel)
    return found, marks, complete


def _load_changed_files(
    root: str,
    rel_paths: list[str],
    previous_marks: dict[str, tuple[int, int, int]],
    tcc_roots: tuple[str, ...],
) -> tuple[dict[str, tuple[int, int, int]], list[tuple[str, str]]]:
    new_marks: dict[str, tuple[int, int, int]] = {}
    changed: list[tuple[str, str]] = []
    for rel in rel_paths:
        if not rel or os.path.isabs(rel) or ".." in Path(rel).parts:
            continue
        candidate = os.path.join(root, rel)
        if _is_blocked_root(candidate, tcc_roots):
            continue
        try:
            real = os.path.realpath(candidate)
            if not _is_same_or_inside(real, root):
                continue
            info = os.stat(real)
            if not stat.S_ISREG(info.st_mode) or info.st_size > LARGEST:
                continue
            if is_elsewhere(info):
                continue
            mark = (info.st_mtime_ns, info.st_size, info.st_ino)
        except OSError:
            continue
        new_marks[real] = mark
        if previous_marks.get(real) == mark:
            continue
        try:
            with open(real, "rb") as handle:
                data = handle.read(LARGEST)
            text, _ = texts.read(data)
        except (OSError, texts.NotText):
            continue
        changed.append((real, text))
    return new_marks, changed


def _parse_terms(query: str) -> list[str]:
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", query).strip()
    if not cleaned:
        return []
    terms: list[str] = []
    for raw in cleaned.split():
        norm = unicodedata.normalize("NFC", raw)
        if any(ch.isalnum() for ch in norm):
            terms.append(norm)
            if len(terms) >= _MAX_TERMS:
                break
    return terms


def _fts_query(terms: list[str]) -> str:
    return " ".join(f'"{term.replace(chr(34), chr(34) * 2)}"*' for term in terms)


def _fold(text: str) -> str:
    parts: list[str] = []
    for ch in text:
        decomposed = unicodedata.normalize("NFD", ch)
        base = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
        if base:
            parts.append(base.casefold())
    return "".join(parts)


def _term_in_folded(folded: str, term: str) -> bool:
    needle = _fold(term)
    if not needle:
        return True
    require_start = needle[0].isalnum()
    pos = 0
    while (idx := folded.find(needle, pos)) >= 0:
        if not require_start or idx == 0 or not folded[idx - 1].isalnum():
            return True
        pos = idx + 1
    parts = _ALNUM_RUN.findall(needle)
    if not parts:
        return False
    tokens = [m.group(0) for m in _ALNUM_RUN.finditer(folded)]
    last = len(parts) - 1
    if len(tokens) < len(parts):
        return False
    for idx in range(len(tokens) - len(parts) + 1):
        if all(tokens[idx + offset] == parts[offset] for offset in range(last)):
            if tokens[idx + last].startswith(parts[last]):
                return True
    return False


def _matches_all_terms(fields: tuple[str, ...], terms: list[str]) -> bool:
    folded_fields = [_fold(value) for value in fields if value]
    return all(any(_term_in_folded(field, term) for field in folded_fields) for term in terms)


def _default_agent_for_source(source: str) -> str:
    if source == "claude":
        return "claude"
    if source == "codex":
        return "codex"
    return _LOCAL_AGENT


def _is_regular_non_symlink(path: str) -> bool:
    if not path or "\0" in path or not os.path.isabs(path):
        return False
    if _is_volume_path(path):
        return False
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return not stat.S_ISLNK(info.st_mode) and stat.S_ISREG(info.st_mode)


class ImportStore:
    """Stores, scrubs, searches, and continues imported external conversations."""

    def __init__(self, db: Database, *, home: Path | None = None) -> None:
        self._db = db
        self._home = Path(home) if home is not None else None
        self._projects: OrderedDict[str, _ProjectEntry] = OrderedDict()
        self._project_locks: dict[str, asyncio.Lock] = {}
        self._continue_locks: dict[str, list[Any]] = {}
        self._scan_lock = asyncio.Lock()
        self._is_scanning = False

    @property
    def is_scanning(self) -> bool:
        return self._is_scanning

    def _active_home(self) -> Path:
        return self._home if self._home is not None else Path.home()

    def _blocked_roots(self) -> tuple[str, ...]:
        home = self._active_home()
        return _tcc_roots(home, Path.home())

    def _norm_homes(self) -> frozenset[str]:
        homes = {self._active_home(), Path.home()}
        normed: set[str] = set()
        for home in homes:
            normed.add(_norm_for_compare(os.path.abspath(home)))
            normed.add(_norm_for_compare(os.path.realpath(home)))
        return frozenset(normed)

    def _lock_for_project(self, root: str) -> asyncio.Lock:
        lock = self._project_locks.get(root)
        if lock is None:
            lock = self._project_locks[root] = asyncio.Lock()
        return lock

    def _global_only_values(self) -> Values | None:
        _, entries = _snapshot_shared(get_global_values())
        if not entries:
            return None
        combined = Values()
        _merge_into_values(combined, entries)
        return combined

    def _combined_values(self, entry: _ProjectEntry) -> Values:
        shared_mark, shared_entries = _snapshot_shared(get_global_values())
        if entry.combined is None or entry.shared_mark != shared_mark:
            combined = Values()
            _merge_into_values(combined, entry.values._names)
            _merge_into_values(combined, shared_entries)
            entry.combined = combined
            entry.shared_mark = shared_mark
        return entry.combined

    def _evict_project_cache(self) -> None:
        while len(self._projects) > _MAX_PROJECT_CACHE:
            evicted_root, _ = self._projects.popitem(last=False)
            if evicted_root in self._project_locks and not self._project_locks[evicted_root].locked():
                self._project_locks.pop(evicted_root, None)

    async def _values_for_project(
        self,
        project: str,
        *,
        force: bool = False,
        resolved: tuple[str, str] | None = None,
        resolve_provided: bool = False,
    ) -> tuple[Values | None, str | None, bool]:
        tcc_roots = self._blocked_roots()
        if not project or _is_preblocked_path(project, tcc_roots):
            return self._global_only_values(), None, False
        if not resolve_provided:
            resolved = await asyncio.to_thread(
                _resolve_project_root, project, self._norm_homes(), tcc_roots
            )
        if resolved is None:
            self._projects.pop(project, None)
            return self._global_only_values(), None, False
        root, kind = resolved

        async with self._lock_for_project(root):
            entry = self._projects.get(root)
            now = time.monotonic()
            if entry is not None:
                self._projects.move_to_end(root)
                if now < entry.retry_after and not force:
                    return self._combined_values(entry), root, False
                if not force and not await asyncio.to_thread(_is_entry_stale, entry, now):
                    return self._combined_values(entry), root, False
            else:
                entry = _ProjectEntry(root=root)
                self._projects[root] = entry
                self._evict_project_cache()

            started = time.monotonic()
            deadline = started + _ENV_SCAN_TIMEOUT_S
            previous_marks = {} if force else entry.file_marks
            try:
                if kind == "home":
                    new_marks, changed, dir_marks, complete = await asyncio.to_thread(
                        _scan_home_env_files, root, previous_marks, tcc_roots
                    )
                elif kind == "git":
                    kept = await asyncio.wait_for(
                        files_with_keys(root),
                        timeout=_ENV_SCAN_TIMEOUT_S,
                    )
                    new_marks, changed = await asyncio.to_thread(
                        _load_changed_files, root, kept.paths, previous_marks, tcc_roots
                    )
                    dir_marks, complete = await asyncio.to_thread(
                        _scan_dir_marks, root, new_marks, tcc_roots, deadline
                    )
                else:
                    rel_paths, dir_marks, complete = await asyncio.wait_for(
                        asyncio.to_thread(_walk_non_git_env_files, root, tcc_roots, deadline),
                        timeout=_ENV_SCAN_TIMEOUT_S,
                    )
                    new_marks, changed = await asyncio.to_thread(
                        _load_changed_files, root, rel_paths, previous_marks, tcc_roots
                    )
            except (TimeoutError, asyncio.TimeoutError, GitProblem, OSError):
                logger.warning("Skipped project .env scan after timeout or read error.")
                entry.checked_at = time.monotonic()
                entry.retry_after = entry.checked_at + _TIMEOUT_BACKOFF_S
                return self._combined_values(entry), root, False

            before_count = len(entry.values._names)
            for path, content in changed:
                entry.values.learn(path, content)
            learned = len(entry.values._names) > before_count
            if learned:
                entry.combined = None
            entry.file_marks = new_marks
            entry.dir_marks = dir_marks
            entry.dirs_complete = complete
            entry.checked_at = time.monotonic()
            entry.retry_after = 0.0
            return self._combined_values(entry), root, learned

    async def _resolve_values_map(
        self, projects: set[str]
    ) -> tuple[dict[str, Values | None], dict[str, Values]]:
        tcc_roots = self._blocked_roots()
        candidates = [p for p in projects if p and not _is_preblocked_path(p, tcc_roots)]
        resolved_map = (
            await asyncio.to_thread(
                _resolve_projects_batch, candidates, self._norm_homes(), tcc_roots
            )
            if candidates
            else {}
        )
        global_values = self._global_only_values()
        by_scan_root: dict[str, tuple[Values | None, bool]] = {}
        values_by_project: dict[str, Values | None] = {}
        learned_roots: dict[str, Values] = {}
        for project in projects:
            if not project or _is_preblocked_path(project, tcc_roots):
                values_by_project[project] = global_values
                continue
            resolved = resolved_map.get(project)
            if resolved is None:
                values_by_project[project] = global_values
                continue
            scan_root = resolved[0]
            if scan_root in by_scan_root:
                values_by_project[project] = by_scan_root[scan_root][0]
                continue
            values, _, learned = await self._values_for_project(
                project, resolved=resolved, resolve_provided=True
            )
            by_scan_root[scan_root] = (values, learned)
            values_by_project[project] = values
            if learned and values is not None:
                learned_roots[scan_root] = values
        return values_by_project, learned_roots

    async def _reindex_project_rows(self, scan_root: str, values: Values) -> None:
        tcc_roots = self._blocked_roots()

        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT id, project, title, summary, excerpt FROM imported_conversations WHERE project != ''"
                    ) as cur:
                        rows = await cur.fetchall()
                    seen: dict[str, bool] = {}
                    for imp_id, project, title, summary, excerpt in rows:
                        raw_project = str(project or "")
                        if not _is_same_or_inside_resolved(raw_project, scan_root, tcc_roots, seen):
                            continue
                        raw_title = str(title or "")
                        raw_summary = str(summary or "")
                        raw_excerpt = str(excerpt or "")
                        clean_title = _scrub_text(values, raw_title)
                        clean_summary = _trim_words(_scrub_text(values, raw_summary), SUMMARY_MAX_CHARS)
                        clean_excerpt = _scrub_text(values, raw_excerpt)
                        search_project = _apply_values(values, raw_project)
                        if (
                            clean_title == raw_title
                            and clean_summary == raw_summary
                            and clean_excerpt == raw_excerpt
                            and search_project == raw_project
                        ):
                            continue
                        stored_id = str(imp_id)
                        await conn.execute(
                            """
                            UPDATE imported_conversations
                            SET title = ?, summary = ?, excerpt = ?
                            WHERE id = ?
                            """,
                            (clean_title, clean_summary, clean_excerpt, stored_id),
                        )
                        async with conn.execute(
                            "SELECT fts_rowid FROM import_search_map WHERE import_id = ?",
                            (stored_id,),
                        ) as map_cur:
                            old = await map_cur.fetchone()
                        if old is not None:
                            await conn.execute(
                                "DELETE FROM import_search WHERE rowid = ?",
                                (int(old[0]),),
                            )
                        ins_cur = await conn.execute(
                            """
                            INSERT INTO import_search (import_id, project, title, excerpt)
                            VALUES (?, ?, ?, ?)
                            """,
                            (stored_id, search_project, clean_title, clean_excerpt),
                        )
                        await conn.execute(
                            """
                            INSERT OR REPLACE INTO import_search_map (import_id, fts_rowid)
                            VALUES (?, ?)
                            """,
                            (stored_id, int(ins_cur.lastrowid)),
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._db._run_write(_op)

    async def _load_skip_map(self) -> dict[str, tuple[int, int]]:
        marks: dict[str, tuple[int, int]] = {}
        conflicts: set[str] = set()
        async with self._db._connect() as conn:
            await self._db._configure_conn(conn)
            async with conn.execute(
                "SELECT source_path, source_mtime_ns, source_size FROM imported_conversations"
            ) as cur:
                for source_path, mtime_ns, size in await cur.fetchall():
                    key = str(source_path)
                    mark = (int(mtime_ns), int(size))
                    if key in conflicts:
                        continue
                    prev = marks.get(key)
                    if prev is None:
                        marks[key] = mark
                    elif prev != mark:
                        conflicts.add(key)
                        marks.pop(key, None)
        return marks

    async def _load_meta(self) -> tuple[str | None, dict[str, int], dict[str, str | None]]:
        scanned_at: str | None = None
        errors: dict[str, str | None] = {}
        counts: dict[str, int] = {}
        async with self._db._connect() as conn:
            await self._db._configure_conn(conn)
            async with conn.execute("SELECT key, value FROM import_scan_state") as cur:
                for key, value in await cur.fetchall():
                    if key == _SCAN_KEY_AT:
                        scanned_at = str(value)
                    elif key == _SCAN_KEY_ERRORS:
                        try:
                            loaded = json.loads(value)
                            if isinstance(loaded, dict):
                                errors = {
                                    str(k): (str(v) if v is not None else None)
                                    for k, v in loaded.items()
                                }
                        except ValueError:
                            errors = {}
            async with conn.execute(
                "SELECT source, COUNT(*) FROM imported_conversations GROUP BY source"
            ) as cur:
                for source, count in await cur.fetchall():
                    counts[str(source)] = int(count)
        return scanned_at, counts, errors

    def _sources_payload(
        self, counts: dict[str, int], errors: dict[str, str | None]
    ) -> list[dict[str, Any]]:
        return [
            {
                "id": source,
                "count": counts.get(source, 0),
                "error": errors.get(source),
            }
            for source in ALLOWED_SOURCES
        ]

    async def scan(self) -> dict[str, Any]:
        """Run an allowlisted read-only scan across all configured sources and upsert into SQLite/FTS5."""
        if self._scan_lock.locked():
            raise ImportScanRunning("A scan is already running.")
        async with self._scan_lock:
            self._is_scanning = True
            try:
                skip = await self._load_skip_map()
                scans: dict[str, SourceScan] = await asyncio.to_thread(
                    scan_all_sources, self._active_home(), skip=skip
                )
                all_records: list[ConversationRecord] = []
                skipped_total = 0
                source_errors: dict[str, str | None] = {}
                for source in ALLOWED_SOURCES:
                    scan = scans.get(source)
                    if scan is None:
                        continue
                    source_errors[source] = scan.error
                    skipped_total += scan.skipped
                    all_records.extend(scan.items)

                projects = {record.project for record in all_records if record.project}
                values_by_project, learned_roots = await self._resolve_values_map(projects)
                global_values = self._global_only_values()

                scrubbed_rows: list[tuple[Any, ...]] = []
                for record in all_records:
                    values = values_by_project.get(record.project, global_values)
                    imp_id = make_import_id(record.source, record.source_id)
                    title = _scrub_text(values, record.title)
                    summary = _trim_words(_scrub_text(values, record.summary), SUMMARY_MAX_CHARS)
                    excerpt = _scrub_text(values, record.excerpt)
                    search_project = _apply_values(values, record.project)
                    scrubbed_rows.append(
                        (
                            imp_id,
                            record.source,
                            record.source_id,
                            record.project,
                            title,
                            record.updated_at,
                            int(record.message_count),
                            record.resume_kind,
                            summary,
                            excerpt,
                            record.source_path,
                            int(record.source_mtime_ns),
                            int(record.source_size),
                            search_project,
                        )
                    )

                scanned_at = utc_now()
                await self._upsert_scan_rows(scrubbed_rows, scanned_at, source_errors)
                for scan_root, values in learned_roots.items():
                    await self._reindex_project_rows(scan_root, values)
                _, counts, errors = await self._load_meta()
                return {
                    "total": sum(counts.values()),
                    "scanned_at": scanned_at,
                    "is_scanning": False,
                    "indexed": len(scrubbed_rows),
                    "skipped": skipped_total,
                    "sources": self._sources_payload(counts, errors),
                }
            finally:
                self._is_scanning = False

    async def _upsert_scan_rows(
        self,
        rows: list[tuple[Any, ...]],
        scanned_at: str,
        source_errors: dict[str, str | None],
    ) -> None:
        async def _op() -> None:
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    for row in rows:
                        (
                            imp_id,
                            source,
                            source_id,
                            project,
                            title,
                            updated_at,
                            message_count,
                            resume_kind,
                            summary,
                            excerpt,
                            source_path,
                            source_mtime_ns,
                            source_size,
                            search_project,
                        ) = row
                        await conn.execute(
                            """
                            INSERT INTO imported_conversations (
                                id, source, source_id, project, title, updated_at,
                                message_count, resume_kind, summary, excerpt,
                                source_path, source_mtime_ns, source_size
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT (source, source_id) DO UPDATE SET
                                project = excluded.project,
                                title = excluded.title,
                                updated_at = excluded.updated_at,
                                message_count = excluded.message_count,
                                resume_kind = excluded.resume_kind,
                                summary = excluded.summary,
                                excerpt = excluded.excerpt,
                                source_path = excluded.source_path,
                                source_mtime_ns = excluded.source_mtime_ns,
                                source_size = excluded.source_size
                            """,
                            (
                                imp_id,
                                source,
                                source_id,
                                project,
                                title,
                                updated_at,
                                message_count,
                                resume_kind,
                                summary,
                                excerpt,
                                source_path,
                                source_mtime_ns,
                                source_size,
                            ),
                        )
                        async with conn.execute(
                            "SELECT id FROM imported_conversations WHERE source = ? AND source_id = ?",
                            (source, source_id),
                        ) as cur:
                            found = await cur.fetchone()
                        stored_id = str(found[0]) if found is not None else imp_id
                        async with conn.execute(
                            "SELECT fts_rowid FROM import_search_map WHERE import_id = ?",
                            (stored_id,),
                        ) as cur:
                            old = await cur.fetchone()
                        if old is not None:
                            await conn.execute(
                                "DELETE FROM import_search WHERE rowid = ?",
                                (int(old[0]),),
                            )
                        cur = await conn.execute(
                            """
                            INSERT INTO import_search (import_id, project, title, excerpt)
                            VALUES (?, ?, ?, ?)
                            """,
                            (stored_id, search_project, title, excerpt),
                        )
                        await conn.execute(
                            """
                            INSERT OR REPLACE INTO import_search_map (import_id, fts_rowid)
                            VALUES (?, ?)
                            """,
                            (stored_id, int(cur.lastrowid)),
                        )
                    await conn.execute(
                        """
                        INSERT INTO import_scan_state (key, value) VALUES (?, ?)
                        ON CONFLICT (key) DO UPDATE SET value = excluded.value
                        """,
                        (_SCAN_KEY_AT, scanned_at),
                    )
                    await conn.execute(
                        """
                        INSERT INTO import_scan_state (key, value) VALUES (?, ?)
                        ON CONFLICT (key) DO UPDATE SET value = excluded.value
                        """,
                        (_SCAN_KEY_ERRORS, json.dumps(source_errors)),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        await self._db._run_write(_op)

    async def clear_index(self) -> int:
        """Delete cached import rows and FTS5 entries without touching external files or sessions."""
        if self._scan_lock.locked():
            raise ImportScanRunning("A scan is already running.")
        async with self._scan_lock:
            async def _op() -> int:
                async with self._db._connect(isolation_level=None) as conn:
                    await self._db._configure_conn(conn)
                    await conn.execute("BEGIN IMMEDIATE")
                    try:
                        async with conn.execute(
                            "SELECT COUNT(*) FROM imported_conversations"
                        ) as cur:
                            row = await cur.fetchone()
                            removed = int(row[0]) if row else 0
                        await conn.execute("DELETE FROM import_search")
                        await conn.execute("DELETE FROM import_search_map")
                        await conn.execute("DELETE FROM imported_conversations")
                        await conn.execute("DELETE FROM import_scan_state")
                        await conn.execute("COMMIT")
                        return removed
                    except Exception:
                        await conn.execute("ROLLBACK")
                        raise

            return await self._db._run_write(_op)

    async def _fetch_rows_by_ids_on(
        self, conn: sqlite3.Connection | Any, ids: list[str]
    ) -> dict[str, dict[str, Any]]:
        if not ids:
            return {}
        marks = ", ".join("?" for _ in ids)
        async with conn.execute(
            f"""
            SELECT ic.*, s.id AS existing_session_id
            FROM imported_conversations ic
            LEFT JOIN sessions s
              ON s.imported_from = ic.source || ':' || ic.source_id
             AND s.deleted_at IS NULL
            WHERE ic.id IN ({marks})
            """,
            ids,
        ) as cur:
            rows = await cur.fetchall()
        return {str(row["id"]): dict(row) for row in rows}

    async def _query_page(
        self,
        *,
        fts: str,
        source: str | None,
        offset: int,
        limit: int,
    ) -> tuple[int, list[dict[str, Any]]]:
        async with self._db._connect() as conn:
            conn.row_factory = sqlite3.Row
            await self._db._configure_conn(conn)
            try:
                if source is None:
                    async with conn.execute(
                        "SELECT COUNT(*) FROM import_search WHERE import_search MATCH ?",
                        (fts,),
                    ) as cur:
                        count_row = await cur.fetchone()
                        total = int(count_row[0]) if count_row else 0
                    async with conn.execute(
                        """
                        SELECT import_id, bm25(import_search, 0.0, 4.0, 10.0, 1.0) AS score
                        FROM import_search
                        WHERE import_search MATCH ?
                        ORDER BY score ASC
                        LIMIT ? OFFSET ?
                        """,
                        (fts, limit, offset),
                    ) as cur:
                        ranked_ids = [str(row[0]) for row in await cur.fetchall()]
                    if not ranked_ids:
                        return total, []
                    by_id = await self._fetch_rows_by_ids_on(conn, ranked_ids)
                    return total, [by_id[imp_id] for imp_id in ranked_ids if imp_id in by_id]

                async with conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM import_search
                    JOIN import_search_map m ON m.fts_rowid = import_search.rowid
                    JOIN imported_conversations ic ON ic.id = m.import_id
                    WHERE import_search MATCH ? AND ic.source = ?
                    """,
                    (fts, source),
                ) as cur:
                    count_row = await cur.fetchone()
                    total = int(count_row[0]) if count_row else 0
                async with conn.execute(
                    """
                    SELECT ic.*, s.id AS existing_session_id,
                           bm25(import_search, 0.0, 4.0, 10.0, 1.0) AS score
                    FROM import_search
                    JOIN import_search_map m ON m.fts_rowid = import_search.rowid
                    JOIN imported_conversations ic ON ic.id = m.import_id
                    LEFT JOIN sessions s
                      ON s.imported_from = ic.source || ':' || ic.source_id
                     AND s.deleted_at IS NULL
                    WHERE import_search MATCH ? AND ic.source = ?
                    ORDER BY score ASC, ic.updated_at DESC, ic.id ASC
                    LIMIT ? OFFSET ?
                    """,
                    (fts, source, limit, offset),
                ) as cur:
                    rows = [dict(row) for row in await cur.fetchall()]
                return total, rows
            except sqlite3.OperationalError:
                return 0, []

    async def _list_unfiltered_page(
        self,
        *,
        source: str | None,
        offset: int,
        limit: int,
    ) -> tuple[int, list[dict[str, Any]]]:
        where = "WHERE ic.source = ?" if source is not None else ""
        params: tuple[Any, ...] = (source,) if source is not None else ()
        async with self._db._connect() as conn:
            conn.row_factory = sqlite3.Row
            await self._db._configure_conn(conn)
            async with conn.execute(
                f"SELECT COUNT(*) FROM imported_conversations ic {where}",
                params,
            ) as cur:
                count_row = await cur.fetchone()
                total = int(count_row[0]) if count_row else 0
            async with conn.execute(
                f"""
                SELECT ic.*, s.id AS existing_session_id
                FROM imported_conversations ic
                LEFT JOIN sessions s
                  ON s.imported_from = ic.source || ':' || ic.source_id
                 AND s.deleted_at IS NULL
                {where}
                ORDER BY ic.updated_at DESC, ic.id ASC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ) as cur:
                rows = [dict(row) for row in await cur.fetchall()]
        return total, rows

    async def _scrub_items(
        self,
        rows: list[dict[str, Any]],
        terms: list[str] | None,
    ) -> tuple[list[dict[str, Any]], int, dict[str, Values]]:
        projects = {str(row["project"]) for row in rows if row.get("project")}
        values_by_project, learned_roots = await self._resolve_values_map(projects)
        global_values = self._global_only_values()

        items: list[dict[str, Any]] = []
        dropped = 0
        for row in rows:
            raw_project = str(row["project"] or "")
            raw_title = str(row["title"] or "")
            raw_summary = str(row["summary"] or "")
            raw_excerpt = str(row["excerpt"] or "")
            raw_source_path = str(row["source_path"] or "")
            values = values_by_project.get(raw_project, global_values)

            clean_project = _apply_values(values, raw_project)
            clean_title = _scrub_text(values, raw_title)
            clean_summary = _scrub_text(values, raw_summary)
            clean_excerpt = _apply_values(values, raw_excerpt)
            if clean_excerpt != raw_excerpt:
                clean_excerpt = without_secrets(clean_excerpt)
            clean_source_path = _apply_values(values, raw_source_path)

            if terms and (
                clean_project != raw_project
                or clean_title != raw_title
                or clean_excerpt != raw_excerpt
            ):
                if not _matches_all_terms((clean_project, clean_title, clean_excerpt), terms):
                    dropped += 1
                    continue

            items.append(
                {
                    "project": clean_project,
                    "id": str(row["id"]),
                    "source": str(row["source"]),
                    "source_id": str(row["source_id"]),
                    "title": clean_title,
                    "updated_at": str(row["updated_at"]),
                    "message_count": int(row["message_count"]),
                    "resume_kind": str(row["resume_kind"]),
                    "summary": clean_summary,
                    "existing_session_id": (
                        str(row["existing_session_id"])
                        if row["existing_session_id"] is not None
                        else None
                    ),
                    "source_path": clean_source_path,
                }
            )
        return items, dropped, learned_roots

    async def list_imports(
        self,
        *,
        q: str = "",
        source: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Search and paginate indexed conversations, re-scrubbing with fresh project `.env` values."""
        scanned_at, counts, errors = await self._load_meta()
        sources = self._sources_payload(counts, errors)
        bounded_offset = max(0, int(offset))
        bounded_limit = max(1, min(200, int(limit)))
        clean_source = source.strip() if source and source.strip() else None

        if clean_source is not None and clean_source not in ALLOWED_SOURCES:
            return {
                "total": 0,
                "scanned_at": scanned_at,
                "is_scanning": self._is_scanning,
                "sources": sources,
                "groups": [],
            }

        raw_q = q[:_MAX_QUERY_LEN].strip()
        if not raw_q:
            total, rows = await self._list_unfiltered_page(
                source=clean_source, offset=bounded_offset, limit=bounded_limit
            )
            items, _, learned_roots = await self._scrub_items(rows, None)
            for scan_root, values in learned_roots.items():
                await self._reindex_project_rows(scan_root, values)
        else:
            terms = _parse_terms(raw_q)
            if not terms:
                return {
                    "total": 0,
                    "scanned_at": scanned_at,
                    "is_scanning": self._is_scanning,
                    "sources": sources,
                    "groups": [],
                }
            fts = _fts_query(terms)
            reindexed_roots: set[str] = set()
            while True:
                total = 0
                items = []
                dropped_total = 0
                batch_offset = bounded_offset
                hit_cap = False
                restarted = False
                for batch_index in range(_MAX_FILTER_BATCHES):
                    need = bounded_limit - len(items)
                    batch_total, rows = await self._query_page(
                        fts=fts, source=clean_source, offset=batch_offset, limit=need
                    )
                    if batch_index == 0:
                        total = batch_total
                    if not rows:
                        break
                    kept, dropped, learned_roots = await self._scrub_items(rows, terms)
                    new_roots = {
                        root: vals
                        for root, vals in learned_roots.items()
                        if root not in reindexed_roots
                    }
                    if new_roots:
                        for scan_root, values in new_roots.items():
                            await self._reindex_project_rows(scan_root, values)
                            reindexed_roots.add(scan_root)
                        restarted = True
                        break
                    items.extend(kept)
                    dropped_total += dropped
                    if len(items) >= bounded_limit or len(rows) < need:
                        break
                    batch_offset += len(rows)
                    if batch_index == _MAX_FILTER_BATCHES - 1:
                        hit_cap = True
                if restarted:
                    continue
                if hit_cap and dropped_total > 0:
                    total = len(items)
                else:
                    total = max(len(items), total - dropped_total)
                break

        groups_by_project: dict[str, dict[str, Any]] = {}
        for item in items:
            project_key = item["project"]
            group = groups_by_project.get(project_key)
            if group is None:
                group = {
                    "project": project_key,
                    "name": (Path(project_key).name or project_key) if project_key else "",
                    "items": [],
                }
                groups_by_project[project_key] = group
            group["items"].append({k: v for k, v in item.items() if k != "project"})

        return {
            "total": total,
            "scanned_at": scanned_at,
            "is_scanning": self._is_scanning,
            "sources": sources,
            "groups": list(groups_by_project.values()),
        }

    async def _get_row(self, import_id: str) -> dict[str, Any] | None:
        async with self._db._connect() as conn:
            conn.row_factory = sqlite3.Row
            await self._db._configure_conn(conn)
            async with conn.execute(
                "SELECT * FROM imported_conversations WHERE id = ?",
                (import_id,),
            ) as cur:
                row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def _cleanup_copy(self, folder: str) -> None:
        async def _remove() -> None:
            try:
                await remove_copy(folder)
            except (GitProblem, OSError):
                pass

        task = asyncio.create_task(_remove())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            pass

    async def continue_import(
        self,
        import_id: str,
        *,
        default_workspace: str,
        model_for_agent: Any,
        agent_id: str | None = None,
        workspace_path: str | None = None,
        own_copy: bool = False,
        use_summary: bool = False,
        bring_keys_fn: Any = None,
    ) -> ContinueResult:
        """Create or return the Hypergravity session for an imported conversation."""
        row = await self._get_row(import_id)
        if row is None:
            raise ImportNotFound(import_id)

        source = str(row["source"])
        source_id = str(row["source_id"])
        imported_from = f"{source}:{source_id}"

        entry = self._continue_locks.get(imported_from)
        if entry is None:
            entry = [asyncio.Lock(), 0]
            self._continue_locks[imported_from] = entry
        entry[1] += 1
        try:
            async with entry[0]:
                existing = await self._db.get_session_by_imported_from(imported_from)
                if existing is not None:
                    return ContinueResult(
                        session=existing,
                        already_existed=True,
                        resume_kind=str(row["resume_kind"]),
                        imported_from=imported_from,
                    )

                raw_project = str(row["project"] or "")
                values, scan_root, learned = await self._values_for_project(raw_project)
                if learned and scan_root is not None and values is not None:
                    await self._reindex_project_rows(scan_root, values)
                clean_title = _scrub_text(values, str(row["title"] or "")).strip() or "Imported session"
                clean_summary = _trim_words(
                    _scrub_text(values, str(row["summary"] or "")), SUMMARY_MAX_CHARS
                )
                raw_source_path = str(row["source_path"] or "")
                source_exists = await asyncio.to_thread(_is_regular_non_symlink, raw_source_path)
                if not source_exists and not use_summary:
                    raise ImportFileMissing(can_start_with_summary=bool(clean_summary))
                source_uri = _file_uri(_apply_values(values, raw_source_path))

                def _resolve_folder() -> str:
                    if workspace_path is not None:
                        ws = Path(workspace_path).expanduser()
                        if not ws.is_dir():
                            detail = f"Not a folder: {workspace_path}." if ws.exists() else f"Folder doesn’t exist: {workspace_path}."
                            raise ImportWorkspaceError(detail)
                        return str(ws.resolve())
                    if raw_project and not _is_volume_path(raw_project) and Path(raw_project).is_dir():
                        return str(Path(raw_project).resolve())
                    fallback = Path(default_workspace).expanduser()
                    if not fallback.is_dir():
                        detail = f"Not a folder: {default_workspace}." if fallback.exists() else f"Folder doesn’t exist: {default_workspace}."
                        raise ImportWorkspaceError(detail)
                    return str(fallback.resolve())

                folder = await asyncio.to_thread(_resolve_folder)

                chosen_agent = agent_id or _default_agent_for_source(source)
                session_id = str(uuid.uuid4())
                copy_of: str | None = None
                created_copy = False
                try:
                    if own_copy:
                        copy_of = folder
                        folder = await make_copy(folder, session_id)
                        created_copy = True
                        if bring_keys_fn is not None:
                            await bring_keys_fn(copy_of, folder)

                    # Native resume only runs when supported; Claude skips `--resume` in copy mode
                    # and when opened outside the original project folder.
                    can_native = (
                        str(row["resume_kind"]) == "native"
                        and not use_summary
                        and source_exists
                    )
                    if source == "claude" and can_native and chosen_agent == "claude":
                        use_native = copy_of is None and _same_dir(raw_project, folder)
                    elif source == "codex" and can_native and chosen_agent == "codex":
                        use_native = True
                    else:
                        use_native = False

                    resume_kind_used = "native" if use_native else "summary"
                    agent_refs = (
                        {chosen_agent: {"ref": source_id, "seen": None}} if use_native else None
                    )
                    model_id = await model_for_agent(chosen_agent)
                    created = await self._db.create_session(
                        session_id=session_id,
                        title=clean_title,
                        workspace_path=folder,
                        copy_of=copy_of,
                        agent_id=chosen_agent,
                        model_id=model_id,
                        imported_from=imported_from,
                        imported_summary=clean_summary,
                        imported_source_path=source_uri,
                        agent_refs=agent_refs,
                    )
                except sqlite3.IntegrityError:
                    if created_copy:
                        await self._cleanup_copy(folder)
                    winner = await self._db.get_session_by_imported_from(imported_from)
                    if winner is None:
                        raise
                    return ContinueResult(
                        session=winner,
                        already_existed=True,
                        resume_kind=str(row["resume_kind"]),
                        imported_from=imported_from,
                    )
                except BaseException:
                    if created_copy:
                        await self._cleanup_copy(folder)
                    raise

                return ContinueResult(
                    session=created,
                    already_existed=False,
                    resume_kind=resume_kind_used,
                    imported_from=imported_from,
                )
        finally:
            entry[1] -= 1
            if entry[1] == 0 and self._continue_locks.get(imported_from) is entry:
                self._continue_locks.pop(imported_from, None)
