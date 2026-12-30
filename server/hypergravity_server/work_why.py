"""Per-project line origin adapter over `hypergravity_server.origins`.

Each repository keeps one `Origins` SQLite file outside the repository under
`~/.hypergravity/origins/`. Blocking calls run in a worker thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import sqlite3
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import i18n
from .agents.checks import AGENT_NAMES
from .config import get_db_path
from .db import Database
from .files.hiding import looks_secret, without_secrets
from .files.net import Nets
from .git_run import ask
from .git_work import project_of
from .hyg.words import count
from .origins import Origin, Origins
from .origins.journal import is_secret_file
from .origins.lines import Content
from .work_details import line_of

NOTE_CHECKING = "Checking history"  # words: draft
NOTE_MISSING = "Not committed yet"  # words: draft
NOTE_SESSION = "Written in a session"  # words: draft
NOTE_BY_HAND = "Changed by hand"  # words: draft
NOTE_OUTSIDE = "Committed outside Hypergravity"  # words: draft


class LineOrigin(BaseModel):
    kind: Literal["step", "hand", "git"]
    confidence: Literal["exact", "inferred", "around"] = "exact"
    is_held_back: bool = False
    commit: str | None = None
    author: str | None = None
    pull_request: int | None = None
    date: str | None = None
    session: str | None = None
    step: str | None = None
    message: str | None = None
    worker: str | None = None
    checks: Any = None


class WhyLine(BaseModel):
    file: str
    line: int
    kind: Literal["step", "hand", "git"] | None = None
    confidence: Literal["exact", "inferred", "around"] | None = None
    is_held_back: bool = False
    commit: str | None = None
    author: str | None = None
    pull_request: int | None = None
    date: str | None = None
    session: str | None = None
    step: str | None = None
    message_id: str | None = None
    message: str | None = None
    worker: str | None = None
    checks: Any = None
    note: str
    is_looking: bool = False
    origins: list[LineOrigin] = Field(default_factory=list)


def _origins_dir(store_dir: Path | None) -> Path:
    return store_dir if store_dir is not None else get_db_path().parent / "origins"


def _db_path_for(project: str, store_dir: Path | None) -> Path:
    digest = hashlib.sha256(os.path.realpath(project).encode("utf-8")).hexdigest()[:24]
    return _origins_dir(store_dir) / f"{digest}.sqlite"


def _is_secret_path(rel: str) -> bool:
    return is_secret_file(rel) or looks_secret(rel)


def _under(root: str, target: str) -> str | None:
    prefix = root.rstrip(os.sep) + os.sep
    if not target.startswith(prefix):
        return None
    return target[len(prefix) :].replace(os.sep, "/")


async def _repo_root(folder: str) -> str:
    if os.path.isdir(folder):
        if top := await ask(folder, "rev-parse", "--show-toplevel"):
            return os.path.realpath(top)
    return os.path.realpath(folder)


def _resolve_repo_path(toplevel: str, folder: str, path: str | Path) -> tuple[str | None, bool]:
    """Return `(repo_relative_path, is_secret)`, or `(None, False)` if outside `toplevel`."""
    raw = str(path)
    if not raw or "\0" in raw:
        return None, False
    real_top = os.path.realpath(toplevel)
    joined = raw if os.path.isabs(raw) else os.path.join(folder, raw)
    resolved = os.path.realpath(joined)
    resolved_rel = _under(real_top, resolved)
    if resolved_rel is None:
        return None, False
    real_folder = os.path.realpath(folder)
    logical_joined = raw if os.path.isabs(raw) else os.path.join(real_folder, raw)
    logical_rel = _under(real_top, os.path.normpath(logical_joined))
    if logical_rel is None and os.path.isabs(raw):
        logical_rel = _under(os.path.normpath(toplevel), os.path.normpath(raw))
    if logical_rel is None:
        logical_rel = resolved_rel
    is_secret = _is_secret_path(logical_rel) or _is_secret_path(resolved_rel)
    return resolved_rel if is_secret else logical_rel, is_secret


async def _as_git_keeps_it(toplevel: str, rel: str, *contents: Content) -> list[Content]:
    """The same contents with the line ends that Git gives them. In a folder on Windows lines usually end with two
    characters and in Git with one, and a step is only found again when both are the same."""
    raw = [content.encode(errors="surrogateescape") if isinstance(content, str) else content for content in contents]
    if not any(b"\r\n" in content for content in raw if content):
        return list(contents)
    told = await ask(toplevel, "ls-files", "--eol", "--cached", "--others", "-z", "--", f":(literal){rel}")
    if told is None:
        return list(contents)
    # `i/lf w/crlf attr/text=auto eol=lf`, a tab, and then the name.
    index, _, rest = told.split("\0")[0].partition("\t")[0].partition(" ")
    rules = rest.partition("attr/")[2].split()
    if "-text" in rules:
        return list(contents)
    if "text" not in rules:  # Git finds out for itself whether it is a text, and leaves alone what it has like this.
        is_asked = "text=auto" in rules or (await ask(toplevel, "config", "--get", "core.autocrlf") or "").lower() in ("true", "input", "yes", "on", "1")
        if not is_asked or index in ("i/crlf", "i/mixed", "i/-text"):
            return list(contents)
    return [content if content is None or b"\0" in content else content.replace(b"\r\n", b"\n") for content in raw]


def _db_has_row(db_path: Path, query: str, value: str) -> bool:
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            return conn.execute(query, (value,)).fetchone() is not None
    except sqlite3.Error:
        return False


def _db_has_session(db_path: Path, session_id: str) -> bool:
    return _db_has_row(db_path, "SELECT 1 FROM requests WHERE session = ? LIMIT 1", session_id)


def _db_has_commit(db_path: Path, commit_sha: str) -> bool:
    return _db_has_row(db_path, "SELECT 1 FROM landings WHERE commit_id = ? LIMIT 1", commit_sha)


def _follow_in_origins(origins: Origins, old_sha: str, new_sha: str) -> bool:
    with origins._lock:
        exists = (
            origins._journal.db.execute(
                "SELECT 1 FROM landings WHERE commit_id = ? LIMIT 1", (old_sha,)
            ).fetchone()
            is not None
        )
        if not exists:
            return False
        origins.followed(old_sha, new_sha)
        return True


def _short_day(stamp: str | None) -> str | None:
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return i18n.date(parsed, False)


def _worker_label(worker: str) -> str:
    if worker == "local":
        return "Model on this computer"  # words: draft
    return AGENT_NAMES.get(worker, worker)


def _checks_summary(checks: Any) -> str | None:
    if not isinstance(checks, dict):
        return None
    state = checks.get("state")
    passed = checks.get("passed")
    failed = checks.get("failed")
    name = checks.get("name")
    if state == "failed" or (isinstance(failed, int) and not isinstance(failed, bool) and failed > 0):
        if isinstance(failed, int) and not isinstance(failed, bool) and failed > 0:
            return f"{count(failed, 'check')} failed"  # words: draft
        if isinstance(name, str) and name.strip():
            return f"{name.strip()} failed"  # words: draft
        return "checks failed"  # words: draft
    if state == "passed" or (isinstance(passed, int) and not isinstance(passed, bool) and passed > 0):
        if isinstance(passed, int) and not isinstance(passed, bool) and passed > 0:
            return f"{count(passed, 'check')} passed"  # words: draft
        if isinstance(name, str) and name.strip():
            return f"{name.strip()} passed"  # words: draft
        return "checks passed"  # words: draft
    return None


def _outside_note(author: str | None, day: str | None) -> str:
    who = (author or "").strip()
    if who and day:
        return f"Committed by {who} on {day}, outside Hypergravity"  # words: draft
    if who:
        return f"Committed by {who}, outside Hypergravity"  # words: draft
    if day:
        return f"Committed on {day}, outside Hypergravity"  # words: draft
    return NOTE_OUTSIDE


def note_for(origin: LineOrigin) -> str:
    day = _short_day(origin.date)
    if origin.kind == "step":
        parts: list[str] = []
        if day:
            parts.append(f"Asked {day}")  # words: draft
        if origin.worker:
            parts.append(f"{_worker_label(origin.worker)} wrote it")  # words: draft
        if summary := _checks_summary(origin.checks):
            parts.append(summary)
        return line_of(", ".join(parts) if parts else NOTE_SESSION)
    if origin.kind == "hand":
        return line_of(f"Changed by hand on {day}" if day else NOTE_BY_HAND)  # words: draft
    return line_of(_outside_note(origin.author, day))


_OPEN_PROJECTS = 4


class WorkWhy:
    def __init__(
        self,
        db: Database | None = None,
        *,
        store_dir: Path | None = None,
        nets: Nets | None = None,
    ) -> None:
        self._db = db
        self._store_dir = store_dir
        self._owns_nets = nets is None
        self._nets = nets if nets is not None else Nets()
        self._lock = threading.Lock()
        self._closed = False
        self._in_flight = 0
        self._idle = threading.Event()
        self._idle.set()
        self._origins: dict[str, Origins] = {}
        self._session_projects: dict[str, str] = {}
        self._commit_projects: dict[str, str] = {}

    def _sqlite_files(self) -> list[Path]:
        base = _origins_dir(self._store_dir)
        if not base.is_dir():
            return []
        return sorted(path for path in base.glob("*.sqlite") if path.is_file())

    def _origins_for(self, root: str) -> Origins | None:
        with self._lock:
            if self._closed:
                return None
            found = self._origins.pop(root, None)
            if found is None:
                db_path = _db_path_for(root, self._store_dir)
                db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                found = Origins(db_path)
            self._origins[root] = found
            return found

    async def _run_guarded[T](self, fn: Callable[[], T]) -> tuple[bool, T | None]:
        def run() -> tuple[bool, T | None]:
            with self._lock:
                if self._closed:
                    return False, None
                self._in_flight += 1
                self._idle.clear()
            try:
                return True, fn()
            finally:
                with self._lock:
                    self._in_flight -= 1
                    if self._in_flight == 0:
                        try:
                            # Only the last worker can retire a journal. A Git reader may still be indexing.
                            for root in list(self._origins)[:-_OPEN_PROJECTS]:
                                if not self._origins[root].is_reading():
                                    self._origins.pop(root).close()
                        finally:
                            self._idle.set()

        return await asyncio.to_thread(run)

    async def _resolve_project(
        self, session: str | None = None, project: str | Path | None = None
    ) -> str | None:
        if project is not None:
            return await project_of(str(project))
        if session:
            with self._lock:
                known = self._session_projects.get(session)
            if known is not None:
                return known
            if self._db is not None and (found := await self._db.get_session(session)):
                root = await project_of(found.copy_of or found.workspace_path)
                with self._lock:
                    self._session_projects[session] = root
                return root
        return None

    async def _resolve_base_folder(
        self,
        session: str,
        project: str | Path | None,
        folder: str | Path | None,
    ) -> tuple[str, str] | None:
        if folder is not None:
            base = str(folder)
        elif project is not None:
            base = str(project)
        elif self._db is not None and (found := await self._db.get_session(session)):
            base = found.workspace_path
            root = await project_of(found.copy_of or found.workspace_path)
            return root, base
        else:
            known = await self._resolve_project(session, None)
            if known is None:
                return None
            base = known
        root = await project_of(str(project)) if project is not None else await project_of(base)
        return root, base

    async def _refresh_nets(self, net_key: str, *folders: str) -> None:
        existing_dirs = [path for path in dict.fromkeys(folders) if path and os.path.isdir(path)]
        if not existing_dirs:
            return
        # Always rescan via begin() so newly created or recently changed .env files are caught immediately.
        await self._nets.begin(net_key, *existing_dirs)

    def _scrub_text(self, value: str | None, net_key: str) -> str | None:
        if value is None:
            return None
        return without_secrets(self._nets.out_of(net_key, value))

    def _scrub_checks(self, value: Any, net_key: str) -> Any:
        if isinstance(value, str):
            return self._scrub_text(value, net_key)
        if isinstance(value, list):
            return [self._scrub_checks(item, net_key) for item in value]
        if isinstance(value, dict):
            return {
                key: (item if key in ("at", "state") else self._scrub_checks(item, net_key))
                for key, item in value.items()
            }
        return value

    async def _map_origin(
        self,
        origin: Origin,
        folder: str,
        toplevel: str,
        root: str,
        refreshed: set[str],
    ) -> LineOrigin:
        net_key = origin.session or f"why:{root}"
        if net_key not in refreshed:
            await self._refresh_nets(net_key, folder, toplevel, root)
            refreshed.add(net_key)
        author = self._scrub_text(origin.author, net_key)
        # Held-back requests never expose prompt text or the step that carried it.
        message = None if origin.is_held_back else self._scrub_text(origin.message, net_key)
        step = None if origin.is_held_back else origin.step
        worker = (
            self._nets.out_of(net_key, origin.worker)
            if origin.worker and origin.worker not in AGENT_NAMES and origin.worker != "local"
            else origin.worker
        )
        return LineOrigin(
            kind=origin.kind,
            confidence=origin.confidence,
            is_held_back=origin.is_held_back,
            commit=origin.commit,
            author=author,
            pull_request=origin.pull_request,
            date=origin.date,
            session=origin.session,
            step=step,
            message=message,
            worker=worker,
            checks=self._scrub_checks(origin.checks, net_key),
        )

    async def wrote(
        self,
        session: str,
        message: str,
        step: str,
        worker: str,
        path: str | Path,
        before: Content,
        after: Content,
        *,
        project: str | Path | None = None,
        folder: str | Path | None = None,
    ) -> None:
        with self._lock:
            if self._closed:
                return
        resolved = await self._resolve_base_folder(session, project, folder)
        if resolved is None:
            return
        root, base_folder = resolved
        toplevel = await _repo_root(base_folder)
        rel, is_secret = _resolve_repo_path(toplevel, base_folder, path)
        if rel is None or is_secret:
            return
        with self._lock:
            if self._closed:
                return
            self._session_projects[session] = root
        await self._refresh_nets(session, base_folder, toplevel, root)
        # Strip known .env values before writing; leave other secret patterns intact so Origins marks is_held_back.
        kept_message = self._nets.out_of(session, message)
        before, after = await _as_git_keeps_it(toplevel, rel, before, after)

        def record() -> None:
            origins = self._origins_for(root)
            if origins is not None:
                origins.wrote(session, kept_message, step, worker, rel, before, after)

        await self._run_guarded(record)

    async def landed(
        self,
        session: str,
        commit: str,
        checks: object = None,
        *,
        project: str | Path | None = None,
        folder: str | Path | None = None,
    ) -> None:
        sha = commit.strip()
        if not sha:
            return
        with self._lock:
            if self._closed:
                return
        root = await self._resolve_project(session, project or folder)
        if root is None:
            return
        folder_str = str(folder) if folder is not None else ""
        toplevel = await _repo_root(folder_str) if folder_str else ""
        with self._lock:
            if self._closed:
                return
            self._session_projects[session] = root
            self._commit_projects[sha] = root
        await self._refresh_nets(session, folder_str, toplevel, root)
        kept_checks = self._nets.out_of(session, checks)

        def record() -> None:
            origins = self._origins_for(root)
            if origins is not None:
                origins.landed(session, sha, kept_checks)

        await self._run_guarded(record)

    def _follow_project(self, root: str, old_sha: str, new_sha: str) -> None:
        with self._lock:
            open_origins = self._origins.get(root)
        if open_origins is not None:
            if _follow_in_origins(open_origins, old_sha, new_sha):
                with self._lock:
                    self._commit_projects[new_sha] = root
            return
        db_path = _db_path_for(root, self._store_dir)
        if not db_path.is_file() or not _db_has_commit(db_path, old_sha):
            return
        with Origins(db_path) as temp:
            if _follow_in_origins(temp, old_sha, new_sha):
                with self._lock:
                    self._commit_projects[new_sha] = root

    def _follow_all(self, old_sha: str, new_sha: str) -> None:
        with self._lock:
            known = self._commit_projects.get(old_sha)
            open_items = list(self._origins.items())
        open_map = dict(open_items)
        if known is not None and (known_origins := open_map.get(known)) is not None:
            if _follow_in_origins(known_origins, old_sha, new_sha):
                with self._lock:
                    self._commit_projects[new_sha] = known
                return
        open_paths = {_db_path_for(root, self._store_dir).resolve() for root, _ in open_items}
        for root, origins in open_items:
            if _follow_in_origins(origins, old_sha, new_sha):
                with self._lock:
                    self._commit_projects[new_sha] = root
        for db_path in self._sqlite_files():
            if db_path.resolve() in open_paths or not _db_has_commit(db_path, old_sha):
                continue
            with Origins(db_path) as temp:
                _follow_in_origins(temp, old_sha, new_sha)

    async def followed(
        self,
        old: str,
        new: str,
        *,
        project: str | Path | None = None,
    ) -> None:
        old_sha, new_sha = old.strip(), new.strip()
        if not old_sha or not new_sha or old_sha == new_sha:
            return
        with self._lock:
            if self._closed:
                return
        if project is not None:
            root = await project_of(str(project))
            await self._run_guarded(lambda: self._follow_project(root, old_sha, new_sha))
        else:
            await self._run_guarded(lambda: self._follow_all(old_sha, new_sha))

    def _forget_sync(self, root: str | None, session_id: str) -> None:
        if root is not None:
            with self._lock:
                open_origins = self._origins.get(root)
            if open_origins is not None:
                open_origins.forget(session_id)
                return
            db_path = _db_path_for(root, self._store_dir)
            if db_path.is_file() and _db_has_session(db_path, session_id):
                with Origins(db_path) as temp:
                    temp.forget(session_id)
            return
        with self._lock:
            open_items = list(self._origins.items())
        open_paths = {_db_path_for(proj, self._store_dir).resolve() for proj, _ in open_items}
        for _, origins in open_items:
            origins.forget(session_id)
        for db_path in self._sqlite_files():
            if db_path.resolve() in open_paths or not _db_has_session(db_path, session_id):
                continue
            with Origins(db_path) as temp:
                temp.forget(session_id)

    async def forget(
        self,
        session_id: str,
        *,
        project: str | Path | None = None,
    ) -> None:
        if not session_id:
            return
        with self._lock:
            if self._closed:
                return
        root = await self._resolve_project(session_id, project)
        with self._lock:
            if self._closed:
                return
            self._session_projects.pop(session_id, None)
        if self._owns_nets:
            self._nets.forget(session_id)
        await self._run_guarded(lambda: self._forget_sync(root, session_id))

    async def close(self) -> None:
        with self._lock:
            self._closed = True
        await asyncio.to_thread(self._idle.wait)
        with self._lock:
            items = list(self._origins.values())
            self._origins.clear()
        for origins in items:
            await asyncio.to_thread(origins.close)

    async def why(
        self,
        folder: str | Path,
        path: str | Path,
        line: int,
        content: Content,
        *,
        project: str | Path | None = None,
    ) -> WhyLine:
        with self._lock:
            if self._closed:
                return WhyLine(file=str(path), line=line, note=NOTE_MISSING)
        folder_str = str(folder)
        toplevel = await _repo_root(folder_str)
        rel, is_secret = _resolve_repo_path(toplevel, folder_str, path)
        if rel is None or is_secret:
            return WhyLine(file=rel if rel is not None else str(path), line=line, note=NOTE_MISSING)
        root = await project_of(str(project) if project is not None else folder_str)
        (content,) = await _as_git_keeps_it(toplevel, rel, content)

        def lookup() -> tuple[bool, list[Origin] | None]:
            origins = self._origins_for(root)
            if origins is None:
                return False, None
            return True, origins.why(toplevel, rel, line, content)

        ran, outcome = await self._run_guarded(lookup)
        if not ran or outcome is None or not outcome[0]:
            return WhyLine(file=rel, line=line, note=NOTE_MISSING)
        found = outcome[1]
        if found is None:
            return WhyLine(file=rel, line=line, is_looking=True, note=NOTE_CHECKING)
        if not found:
            return WhyLine(file=rel, line=line, note=NOTE_MISSING)
        refreshed: set[str] = set()
        mapped = [
            await self._map_origin(origin, folder_str, toplevel, root, refreshed)
            for origin in found
        ]
        first = mapped[0]
        message_id: str | None = None
        if not first.is_held_back and first.session and first.step and self._db is not None:
            message_id = await self._db.find_message_for_step(first.session, first.step)
        return WhyLine(
            file=rel,
            line=line,
            kind=first.kind,
            confidence=first.confidence,
            is_held_back=first.is_held_back,
            commit=first.commit,
            author=first.author,
            pull_request=first.pull_request,
            date=first.date,
            session=first.session,
            step=first.step,
            message_id=message_id,
            message=first.message,
            worker=first.worker,
            checks=first.checks,
            note=note_for(first),
            is_looking=False,
            origins=mapped,
        )
