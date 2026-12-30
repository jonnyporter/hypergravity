"""Glance snapshot assembly, agent widget validation, and project-scoped secret scrubbing."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import stat
import time
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from . import plan_limits
from . import words
from .files import text as texts
from .files.hiding import Values, without_secrets
from .platform import is_elsewhere

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .agents.catalog import AgentCatalog
    from .db import Database
    from .models import SessionSummary, Work
    from .files import env
    from .work_keeper import WorkKeeper

MAX_WIDGET_SLOTS = 6
MAX_WIDGET_BYTES = 16 * 1024
WIDGET_RATE_LIMIT_SECONDS = 15
DEFAULT_WIDGET_EXPIRES_SECONDS = 6 * 3600
MAX_WIDGET_EXPIRES_SECONDS = 30 * 24 * 3600

MAX_LIMITS = 6
MAX_PUSH_LIMITS = 3
MAX_LIST_ITEMS = 4
TITLE_LIMIT = 40
BY_LIMIT = 32
NOTE_LIMIT = 60
METRIC_VALUE_LIMIT = 16
PROGRESS_VALUE_LIMIT = 20
ITEM_LABEL_LIMIT = 32
ITEM_VALUE_LIMIT = 16
GLANCE_TITLE_LIMIT = 48
GLANCE_LINE_LIMIT = 60

SLOT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$", re.ASCII)
RESERVED_BY_NAMES = frozenset({"hypergravity", "system", "verified", "mac"})
WIDGET_FORMS = frozenset({"metric", "progress", "list", "status"})
WIDGET_STATUSES = frozenset({"waiting", "ready", "working", "done", "failed"})

_COMMON_KEYS = frozenset({"form", "title", "by", "project", "session_id", "expires_in_seconds"})
_FORM_KEYS: dict[str, frozenset[str]] = {
    "metric": _COMMON_KEYS | {"value", "note"},
    "progress": _COMMON_KEYS | {"value", "progress", "note"},
    "list": _COMMON_KEYS | {"items"},
    "status": _COMMON_KEYS | {"status", "note"},
}
_ITEM_KEYS = frozenset({"label", "value"})

# Cloud-only placeholder files would trigger downloads if opened.
_MOST_DIR_MARKS = 512


class WidgetError(RuntimeError):
    """A validation or limit error carrying an HTTP status code and plain detail."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass
class _CachedValues:
    root: str
    values: Values = field(default_factory=Values)
    file_marks: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    dir_marks: dict[str, tuple[int, int]] = field(default_factory=dict)
    dirs_complete: bool = False


def _is_under(path: str, root: str) -> bool:
    path, root = os.path.normcase(path), os.path.normcase(root)
    if path == root:
        return True
    prefix = root if root.endswith(os.sep) else root + os.sep
    return path.startswith(prefix)


def _is_stale(entry: _CachedValues) -> bool:
    if not entry.dirs_complete:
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


def _scan_dir_marks(
    root: str, file_marks: dict[str, tuple[int, int, int]]
) -> tuple[dict[str, tuple[int, int]], bool]:
    # Deferred so importing `glance` (via `notifications`) never pulls in `git_run` before `agents`.
    from .git_work import TOOL_FOLDERS

    marks: dict[str, tuple[int, int]] = {}
    complete = True
    seed = [root, *(os.path.dirname(path) for path in file_marks)]
    for folder in seed:
        try:
            info = os.stat(folder)
            marks[folder] = (info.st_mtime_ns, info.st_ino)
        except OSError:
            continue
    for folder, folders, _ in os.walk(root):
        folders[:] = [name for name in folders if name not in TOOL_FOLDERS and name != ".git"]
        if folder not in marks:
            try:
                info = os.stat(folder)
                marks[folder] = (info.st_mtime_ns, info.st_ino)
            except OSError:
                continue
        if len(marks) >= _MOST_DIR_MARKS:
            complete = False
            break
    return marks, complete


def _load_changed_files(
    root: str,
    rel_paths: list[str],
    previous_marks: dict[str, tuple[int, int, int]],
) -> tuple[dict[str, tuple[int, int, int]], list[tuple[str, str]], dict[str, tuple[int, int]], bool]:
    from .files.where import LARGEST

    new_marks: dict[str, tuple[int, int, int]] = {}
    changed: list[tuple[str, str]] = []
    for rel in rel_paths:
        full = os.path.join(root, rel)
        try:
            info = os.stat(full)
            if not stat.S_ISREG(info.st_mode) or info.st_size > LARGEST:
                continue
            if is_elsewhere(info):
                continue
            mark = (info.st_mtime_ns, info.st_size, info.st_ino)
        except OSError:
            continue
        new_marks[full] = mark
        if previous_marks.get(full) == mark:
            continue
        try:
            with open(full, "rb") as handle:
                data = handle.read(LARGEST)
            text, _ = texts.read(data)
        except (OSError, texts.NotText):
            continue
        changed.append((full, text))
    dir_marks, complete = _scan_dir_marks(root, new_marks)
    return new_marks, changed, dir_marks, complete


class WidgetScrubber:
    """Loads project secret values via `files_with_keys`, refreshed on mtimes and `keys.on_change`."""

    def __init__(
        self,
        db: Database,
        *,
        work: WorkKeeper | None = None,
        agent: AgentRunner | None = None,
    ) -> None:
        self._db = db
        self._work = work
        self._agent = agent
        self._projects: dict[str, _CachedValues] = {}
        self._root_of: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, root: str) -> asyncio.Lock:
        lock = self._locks.get(root)
        if lock is None:
            lock = self._locks[root] = asyncio.Lock()
        return lock

    async def _root_for(self, folder: str) -> str | None:
        from .git_run import ask

        real = os.path.realpath(folder)
        if not os.path.isdir(real):
            return None
        cached = self._root_of.get(real)
        if cached is not None and os.path.isdir(cached):
            return cached
        top = await ask(real, "rev-parse", "--show-toplevel")
        root = os.path.realpath(top) if top and os.path.isdir(top) else real
        self._root_of[real] = root
        return root

    async def refresh_folder(self, folder: str, *, force: bool = False) -> str | None:
        from .files.where import files_with_keys
        from .work_agreed import _secret_paths_in

        root = await self._root_for(folder)
        if root is None:
            return None
        async with self._lock_for(root):
            entry = self._projects.get(root)
            if entry is not None and not force and not _is_stale(entry):
                return root
            if entry is None:
                entry = self._projects[root] = _CachedValues(root=root)
            kept = await files_with_keys(root)
            secret_paths = await _secret_paths_in(root, kept.has_git)
            rel_paths = list(dict.fromkeys((*kept.paths, *secret_paths)))
            previous_marks = {} if force else entry.file_marks
            new_marks, changed, dir_marks, complete = await asyncio.to_thread(
                _load_changed_files, root, rel_paths, previous_marks
            )
            for full, text in changed:
                entry.values.learn(full, text)
            entry.file_marks = new_marks
            entry.dir_marks = dir_marks
            entry.dirs_complete = complete
            return root

    async def on_keys_change(self, full: str, before: env.Env, now: env.Env) -> None:
        _ = before, now
        real_full = os.path.realpath(full)
        matched_roots = [root for root in list(self._projects) if _is_under(real_full, root)]
        if not matched_roots:
            root = await self._root_for(os.path.dirname(real_full))
            if root is not None:
                matched_roots = [root]
        for root in matched_roots:
            await self.refresh_folder(root, force=True)

    async def values_for(
        self,
        *,
        project: str | None = None,
        session_id: str | None = None,
    ) -> Values:
        from .files.net import get_global_values
        from .work_agreed import _merge_values

        folders: list[str] = []
        net_ids: list[str] = []
        sessions: list[SessionSummary] | None = None

        if session_id:
            session = await self._db.get_session(session_id)
            if session is not None:
                net_ids.append(session.id)
                folders.extend(self._folders_of(session))

        if project:
            real_project = os.path.realpath(os.path.expanduser(project))
            if os.path.isdir(real_project):
                folders.append(real_project)
            if sessions is None:
                sessions = await self._db.list_sessions(include_archived=True)
            for s in sessions:
                s_folders = self._folders_of(s)
                if any(
                    _is_under(real_project, os.path.realpath(item))
                    for item in s_folders
                ):
                    net_ids.append(s.id)
                    folders.extend(s_folders)

        if not folders:
            if sessions is None:
                sessions = await self._db.list_sessions(include_archived=True)
            for s in sessions:
                net_ids.append(s.id)
                folders.extend(self._folders_of(s))

        merged = Values()
        seen_roots: set[str] = set()
        for folder in dict.fromkeys(folders):
            root = await self.refresh_folder(folder)
            if root is None or root in seen_roots:
                continue
            seen_roots.add(root)
            cached = self._projects.get(root)
            if cached is not None:
                _merge_values(merged, cached.values)

        if self._agent is not None:
            nets = self._agent.nets
            nets_of = getattr(nets, "_of", None)
            if isinstance(nets_of, dict):
                for sid in dict.fromkeys(net_ids):
                    net = nets_of.get(sid)
                    if net is not None and isinstance(getattr(net, "values", None), Values):
                        _merge_values(merged, net.values)
        shared = get_global_values()
        if isinstance(shared, Values):
            _merge_values(merged, shared)
        return merged

    def _folders_of(self, session: SessionSummary) -> list[str]:
        candidates = [session.workspace_path, session.copy_of]
        if self._work is not None:
            candidates.append(self._work.project_of(session))
        return [folder for folder in candidates if folder]

    async def scrub_session(self, session: SessionSummary, text: str) -> str:
        if not text:
            return text
        values = await self.values_for(session_id=session.id)
        return scrub_text(values, text)


def scrub_text(values: Values, text: str) -> str:
    if not text:
        return text
    return without_secrets(values.out_of(text))


def _strip_invisible(text: str) -> str:
    return "".join(ch for ch in text if unicodedata.category(ch) not in ("Cf", "Co", "Cn"))


def _clean_line(text: str) -> str:
    return words.strip_escapes(_strip_invisible(text))


def _scrub_and_cap(text: str, values: Values, limit: int) -> str:
    cleaned = _clean_line(scrub_text(values, _clean_line(text)))
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value in (0, 1)
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _is_reserved_by(text: str) -> bool:
    return unicodedata.normalize("NFKC", text).casefold() in RESERVED_BY_NAMES


def safe_caller_by(raw: Any, *, fallback: str) -> str:
    """Sanitize a derived caller label and never emit a reserved name."""
    if not isinstance(raw, str):
        return fallback
    cleaned = _clean_line(raw)
    if not cleaned or _is_reserved_by(cleaned):
        return fallback
    capped = cleaned[:BY_LIMIT].rstrip()
    if not capped or _is_reserved_by(capped):
        return fallback
    return capped


def validate_slot(slot: str) -> str:
    if not isinstance(slot, str) or not SLOT_ID_RE.fullmatch(slot):
        raise WidgetError(422, words.WIDGET_BAD_FORM)
    return slot


def _check_reserved_by(raw_by: Any) -> str | None:
    if raw_by is None:
        return None
    if not isinstance(raw_by, str):
        raise WidgetError(422, words.WIDGET_BAD_BY)
    cleaned = _clean_line(raw_by)
    if not cleaned or _is_reserved_by(cleaned):
        raise WidgetError(422, words.WIDGET_BAD_BY)
    capped = cleaned[:BY_LIMIT].rstrip()
    if not capped or _is_reserved_by(capped):
        raise WidgetError(422, words.WIDGET_BAD_BY)
    return cleaned


def _parse_optional_str(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise WidgetError(422, words.WIDGET_BAD_FORM)
    return value


def _parse_optional_path(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or "\0" in value:
        raise WidgetError(422, words.WIDGET_BAD_FORM)
    stripped = value.strip()
    return stripped or None


async def save_widget(
    db: Database,
    scrubber: WidgetScrubber,
    slot: str,
    data: Any,
    *,
    caller_by: str | None = None,
    default_by: str = "hyg",
    check_project: Callable[[str], Awaitable[str]] | None = None,
    wall_clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Validate, scrub, rate-limit, and store one agent widget slot."""
    slot_id = validate_slot(slot)
    if not isinstance(data, dict):
        raise WidgetError(422, words.WIDGET_BAD_FORM)
    try:
        raw_bytes = len(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise WidgetError(422, words.WIDGET_BAD_FORM) from exc
    if raw_bytes > MAX_WIDGET_BYTES:
        raise WidgetError(422, words.WIDGET_BAD_FORM)

    form = data.get("form")
    if not isinstance(form, str) or form not in WIDGET_FORMS:
        raise WidgetError(422, words.WIDGET_BAD_FORM)
    if any(key not in _FORM_KEYS[form] for key in data):
        raise WidgetError(422, words.WIDGET_BAD_FORM)

    raw_title = data.get("title")
    if not isinstance(raw_title, str) or not _clean_line(raw_title):
        raise WidgetError(422, words.WIDGET_BAD_FORM)

    raw_expires = data.get("expires_in_seconds")
    if raw_expires is None:
        expires_in = DEFAULT_WIDGET_EXPIRES_SECONDS
    elif _is_int(raw_expires) and 1 <= raw_expires <= MAX_WIDGET_EXPIRES_SECONDS:
        expires_in = int(raw_expires)
    else:
        raise WidgetError(422, words.WIDGET_BAD_FORM)

    # Always reject reserved `by` even when caller identity overrides the stored value.
    checked_by = _check_reserved_by(data.get("by"))

    raw_project = _parse_optional_path(data, "project")
    raw_session_id = _parse_optional_path(data, "session_id")
    if raw_project is not None and check_project is not None:
        raw_project = await check_project(raw_project)

    raw_value: str | None = None
    raw_progress: float | None = None
    raw_note: str | None = None
    raw_status: str | None = None
    raw_items: list[tuple[str, str]] = []

    if form == "metric":
        value = data.get("value")
        if not isinstance(value, str) or not _clean_line(value):
            raise WidgetError(422, words.WIDGET_BAD_FORM)
        raw_value = value
        raw_note = _parse_optional_str(data, "note")
    elif form == "progress":
        value = data.get("value")
        prog = data.get("progress")
        if not isinstance(value, str) or not _clean_line(value):
            raise WidgetError(422, words.WIDGET_BAD_FORM)
        if not _is_number(prog) or not (0.0 <= float(prog) <= 1.0):
            raise WidgetError(422, words.WIDGET_BAD_FORM)
        raw_value = value
        raw_progress = float(prog)
        raw_note = _parse_optional_str(data, "note")
    elif form == "list":
        items = data.get("items")
        if not isinstance(items, list) or len(items) > MAX_LIST_ITEMS:
            raise WidgetError(422, words.WIDGET_BAD_FORM)
        for item in items:
            if not isinstance(item, dict) or set(item.keys()) != _ITEM_KEYS:
                raise WidgetError(422, words.WIDGET_BAD_FORM)
            label, item_val = item.get("label"), item.get("value")
            if not isinstance(label, str) or not _clean_line(label) or not isinstance(item_val, str):
                raise WidgetError(422, words.WIDGET_BAD_FORM)
            raw_items.append((label, item_val))
    elif form == "status":
        status = data.get("status")
        if not isinstance(status, str) or status not in WIDGET_STATUSES:
            raise WidgetError(422, words.WIDGET_BAD_FORM)
        raw_status = status
        raw_note = _parse_optional_str(data, "note")

    values = await scrubber.values_for(project=raw_project, session_id=raw_session_id)

    title = _scrub_and_cap(raw_title, values, TITLE_LIMIT)
    if not title:
        raise WidgetError(422, words.WIDGET_BAD_FORM)
    value_out = _scrub_and_cap(raw_value, values, METRIC_VALUE_LIMIT if form == "metric" else PROGRESS_VALUE_LIMIT) if raw_value is not None else None
    if raw_value is not None and not value_out:
        raise WidgetError(422, words.WIDGET_BAD_FORM)
    note_out = (_scrub_and_cap(raw_note, values, NOTE_LIMIT) or None) if raw_note is not None else None
    items_out = [
        {
            "label": _scrub_and_cap(label, values, ITEM_LABEL_LIMIT),
            "value": _scrub_and_cap(item_val, values, ITEM_VALUE_LIMIT),
        }
        for label, item_val in raw_items
    ]
    if any(not entry["label"] for entry in items_out):
        raise WidgetError(422, words.WIDGET_BAD_FORM)

    if caller_by is not None:
        by_out = safe_caller_by(_scrub_and_cap(caller_by, values, BY_LIMIT), fallback=default_by)
    elif checked_by is not None:
        by_out = _scrub_and_cap(checked_by, values, BY_LIMIT)
        if not by_out or _is_reserved_by(by_out):
            raise WidgetError(422, words.WIDGET_BAD_BY)
    else:
        by_out = safe_caller_by(default_by, fallback="hyg")

    payload = {
        "title": title,
        "value": value_out,
        "progress": raw_progress,
        "note": note_out,
        "status": raw_status,
        "items": items_out,
    }
    payload_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    now = int(wall_clock() if wall_clock is not None else time.time())
    expires_at = now + expires_in
    preview_row = {
        "slot": slot_id,
        "form": form,
        **payload,
        "by": by_out,
        "updated_at": now,
        "expires_at": expires_at,
    }
    if len(json.dumps(preview_row, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) > MAX_WIDGET_BYTES:
        raise WidgetError(422, words.WIDGET_BAD_FORM)

    outcome, saved = await db.put_agent_widget(
        slot=slot_id,
        form=form,
        payload_json=payload_json,
        by=by_out,
        updated_at=now,
        expires_at=expires_at,
        max_slots=MAX_WIDGET_SLOTS,
        min_interval=WIDGET_RATE_LIMIT_SECONDS,
    )
    if outcome == "full":
        raise WidgetError(409, words.WIDGET_TOO_FULL)
    if outcome == "too_fast":
        raise WidgetError(429, words.WIDGET_TOO_FAST)
    assert saved is not None
    return saved


def is_later_active(later_until: str | None, now: datetime) -> bool:
    if not later_until:
        return False
    if later_until == "needs_you":
        return True
    try:
        parsed = datetime.fromisoformat(later_until.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return False
    return parsed > now


def parse_iso_unix(stamp: str | None) -> int | None:
    if not stamp:
        return None
    try:
        return int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(UTC).timestamp())
    except ValueError:
        return None


def build_top_dict(
    session: SessionSummary,
    work: Work,
    *,
    title: str,
    project: str,
    line: str,
) -> dict[str, Any]:
    from .work_details import line_of

    asks = work.asks
    trimmed_line = line_of(line, GLANCE_LINE_LIMIT)
    at_stake = bool(asks.at_stake) if asks is not None else False
    fits = bool(
        asks is not None
        and asks.fits_banner
        and line == work.line
        and trimmed_line == work.line
    )
    return {
        "session_id": session.id,
        "title": line_of(title, GLANCE_TITLE_LIMIT),
        "project": project,
        "line": trimmed_line,
        "state": work.state,
        "why": work.why,
        "pinned": bool(session.pinned),
        "at_stake": at_stake,
        "fits_banner": fits,
        "started_at": parse_iso_unix(session.active_started_at or session.updated_at),
    }


def collect_limits(
    catalog: AgentCatalog,
    *,
    now: float,
    limit: int = MAX_LIMITS,
) -> list[dict[str, Any]]:
    pacer = catalog.pacer
    rows: list[dict[str, Any]] = []
    for info in catalog.infos():
        outlook = pacer.outlook(info.id, now)
        if outlook is None:
            continue
        readings = [entry.model_dump() for entry in info.usage] or pacer.readings(info.id, now)
        if not readings and outlook.used_up_until:
            left, resets = 0.0, outlook.used_up_until
        else:
            # A projected next window is not a reading. Keep the actual reset for stale snapshots.
            main = max(readings or pacer.readings(info.id), key=lambda row: plan_limits.rank(row["name"]), default=None)
            if main is None:
                continue
            left, resets = 1 - main["used"], main["resets_at"]
        known = pacer._plans.get(info.id)
        if outlook.used_up_until is not None or outlook.left <= 0.0:
            pace = "used_up"
        elif pacer._saves(known, now):
            pace = "saving"
        else:
            pace = "plenty"
        rows.append(
            {
                "agent_id": info.id,
                "name": info.name,
                "left": max(0.0, min(1.0, left)),
                "resets_at": int(resets) if resets is not None else None,
                "seen_at": int(outlook.seen_at),
                "pace": pace,
            }
        )
    rows.sort(key=lambda item: (item["left"], item["agent_id"]))
    return rows[:limit]


async def build_glance(
    *,
    db: Database,
    agent: AgentRunner,
    work_keeper: WorkKeeper,
    scrubber: WidgetScrubber,
    wall_clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    now_ts = wall_clock() if wall_clock is not None else time.time()
    now_dt = datetime.fromtimestamp(now_ts, UTC)
    sessions = await db.list_sessions(include_archived=False)
    needs_you = working = ready = 0
    top_pair: tuple[SessionSummary, Work] | None = None
    for session in sessions:
        if session.archived_at is not None or is_later_active(session.later_until, now_dt):
            continue
        live_session = agent.with_status(session)
        work = work_keeper.work_for(live_session)
        if work.state == "needs_you":
            needs_you += 1
        elif work.state == "working":
            working += 1
        elif work.state == "ready":
            ready += 1
        else:
            continue
        if top_pair is None or work.order < top_pair[1].order:
            top_pair = (live_session, work)

    top: dict[str, Any] | None = None
    if top_pair is not None:
        from .work_details import project_name

        top_session, top_work = top_pair
        values = await scrubber.values_for(session_id=top_session.id)
        top = build_top_dict(
            top_session,
            top_work,
            title=scrub_text(values, top_session.title),
            project=scrub_text(values, project_name(top_session)),
            line=scrub_text(values, top_work.line),
        )

    return {
        "updated_at": int(now_ts),
        "counts": {"needs_you": needs_you, "working": working, "ready": ready},
        "top": top,
        "limits": collect_limits(agent.agents, now=now_ts, limit=MAX_LIMITS),
        "widgets": (await db.list_agent_widgets())[:MAX_WIDGET_SLOTS],
    }
