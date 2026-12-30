"""Full-text session search backed by SQLite FTS5 with project-scoped .env secret scrubbing."""

from __future__ import annotations

import asyncio
import json
import os
import re
import stat
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, Query, Request, Response

from .db import Database
from .rights import allow
from .files import env
from .files import text as texts
from .files.hiding import Values, looks_secret, without_secrets
from .files.where import LARGEST, files_with_keys
from .git_run import GIT_UNAVAILABLE, run
from .git_work import TOOL_FOLDERS
from .models import SessionSummary
from .platform import is_elsewhere

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

_BATCH_SIZE = 100
_MAX_TERMS = 16
_MAX_QUERY_LEN = 500
_MOST_DIR_MARKS = 2048
_INCOMPLETE_TTL_SECONDS = 10.0
_MOST_SESSION_CACHE = 8192
_SNIPPET_MAX = 180
_SNIPPET_BEFORE = 60
_INLINE_REINDEX_CAP = 100
_ALNUM_RUN = re.compile(r"[^\W_]+")
_BACKFILL_DONE_KEY = "backfill_done"


@dataclass
class _ProjectEntry:
    root: str
    values: Values = field(default_factory=Values)
    file_marks: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    dir_marks: dict[str, tuple[int, int]] = field(default_factory=dict)
    dirs_complete: bool = False
    refreshed_at: float = 0.0


def _snapshot_values(values: Values) -> Values:
    copied = Values()
    copied._names = dict(values._names)
    copied._longest_first = list(values._longest_first)
    return copied


def _is_under(path: str, root: str) -> bool:
    path, root = os.path.normcase(path), os.path.normcase(root)
    if path == root:
        return True
    prefix = root if root.endswith(os.sep) else root + os.sep
    return path.startswith(prefix)


def _is_stale(entry: _ProjectEntry, now: float | None = None) -> bool:
    if not entry.dirs_complete:
        current = time.monotonic() if now is None else now
        if current - entry.refreshed_at >= _INCOMPLETE_TTL_SECONDS:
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


def _scan_dir_marks(root: str, file_marks: dict[str, tuple[int, int, int]]) -> tuple[dict[str, tuple[int, int]], bool]:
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


def _fold_with_spans(text: str) -> tuple[str, list[int], list[int]]:
    folded: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    for idx, ch in enumerate(text):
        decomposed = unicodedata.normalize("NFD", ch)
        base = "".join(c for c in decomposed if unicodedata.category(c) != "Mn")
        if not base:
            continue
        for lowered in base.casefold():
            folded.append(lowered)
            starts.append(idx)
            ends.append(idx + 1)
    return "".join(folded), starts, ends


def _find_term_in_folded(folded: str, term: str) -> tuple[int, int] | None:
    needle = _fold(term)
    if not needle:
        return None
    require_start = needle[0].isalnum()
    pos = 0
    while (idx := folded.find(needle, pos)) >= 0:
        if not require_start or idx == 0 or not folded[idx - 1].isalnum():
            return idx, idx + len(needle)
        pos = idx + 1

    # Match FTS5 phrase semantics when punctuation acted as a separator in the query term.
    parts = _ALNUM_RUN.findall(needle)
    if not parts:
        return None
    tokens = [(m.start(), m.end(), m.group(0)) for m in _ALNUM_RUN.finditer(folded)]
    last = len(parts) - 1
    if len(tokens) < len(parts):
        return None
    for idx in range(len(tokens) - len(parts) + 1):
        if all(tokens[idx + offset][2] == parts[offset] for offset in range(last)):
            end_start, _, end_word = tokens[idx + last]
            if end_word.startswith(parts[last]):
                return tokens[idx][0], end_start + len(parts[last])
    return None


def _find_span(text: str, term: str) -> tuple[int, int] | None:
    folded, starts, ends = _fold_with_spans(text)
    found = _find_term_in_folded(folded, term)
    if found is None:
        return None
    fs, fe = found
    orig_start = starts[fs]
    orig_end = ends[fe - 1]
    while orig_end < len(text) and unicodedata.category(text[orig_end]) == "Mn":
        orig_end += 1
    return orig_start, orig_end


def _make_snippet(text: str, span: tuple[int, int]) -> tuple[str, list[int]]:
    s, e = span
    if len(text) <= _SNIPPET_MAX:
        return text, [texts.units(text[:s]), texts.units(text[s:e])]
    start = max(0, s - _SNIPPET_BEFORE)
    if start > 0:
        next_space = text.find(" ", start, min(len(text), start + 16))
        if next_space >= 0 and next_space < s:
            start = next_space + 1
    end = min(len(text), max(e + 40, start + _SNIPPET_MAX))
    if end < len(text):
        prev_space = text.rfind(" ", e, end)
        if prev_space > e and end - prev_space <= 16:
            end = prev_space
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    snippet = f"{prefix}{text[start:end]}{suffix}"
    rel_s = max(0, min(len(snippet), len(prefix) + (s - start)))
    rel_e = max(rel_s, min(len(snippet), len(prefix) + (e - start)))
    return snippet, [texts.units(snippet[:rel_s]), texts.units(snippet[rel_s:rel_e])]


def _meta_fields(session: SessionSummary, record_json: str | None) -> list[tuple[str, str]]:
    record: dict[str, Any] = {}
    if record_json:
        try:
            loaded = json.loads(record_json)
            if isinstance(loaded, dict):
                record = loaded
        except ValueError:
            record = {}
    fields: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, value: str | None) -> None:
        if value and (kind, value) not in seen:
            seen.add((kind, value))
            fields.append((kind, value))

    facts = record.get("facts") if isinstance(record.get("facts"), dict) else {}
    branch = facts.get("branch") if isinstance(facts.get("branch"), str) else None
    target = facts.get("target") if isinstance(facts.get("target"), str) else None
    if not target and isinstance(record.get("target"), str):
        target = record.get("target")
    add("branch", branch)
    add("branch", target)
    for key, source in (("touched", record), ("paths", facts)):
        raw_paths = source.get(key)
        if not isinstance(raw_paths, list):
            continue
        for path in raw_paths:
            if isinstance(path, str) and path and not looks_secret(path):
                add("file", path)
    request = record.get("request") if isinstance(record.get("request"), dict) else {}
    number = request.get("number")
    if isinstance(number, int) and not isinstance(number, bool):
        add("pr", f"#{number}")
    project = record.get("project") if isinstance(record.get("project"), str) else None
    add("project", Path(project or session.copy_of or session.workspace_path).name)
    return fields


def _apply_values_and_nets(
    text: str,
    values_list: list[Values],
    nets_out: Callable[[str, str], str] | None,
    session_id: str,
) -> str:
    if not text:
        return text
    cleaned = text
    for values in values_list:
        cleaned = values.out_of(cleaned)
    if nets_out is not None:
        cleaned = str(nets_out(session_id, cleaned))
    return cleaned


def _apply_scrub(
    text: str,
    values_list: list[Values],
    nets_out: Callable[[str, str], str] | None,
    session_id: str,
) -> str:
    if not text:
        return text
    return without_secrets(_apply_values_and_nets(text, values_list, nets_out, session_id))


def _scrub_payload(
    value: Any,
    scrub_fn: Callable[[str], str],
    values_and_nets: Callable[[str], str],
    key: str = "",
) -> Any:
    if isinstance(value, str):
        if key == "type" or key.endswith("id"):
            return value
        if key == "piece":
            return values_and_nets(value)
        return scrub_fn(value)
    if isinstance(value, dict):
        return {k: _scrub_payload(v, scrub_fn, values_and_nets, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_payload(item, scrub_fn, values_and_nets, key) for item in value]
    return value


class SearchIndex:
    """FTS5 session search with batched backfill and project-scoped `.env` scrubbing."""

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
        self._nets = agent.nets if agent is not None else None
        self._projects: dict[str, _ProjectEntry] = {}
        self._root_of: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._session_folders: OrderedDict[str, tuple[str, ...]] = OrderedDict()
        self._session_roots: OrderedDict[str, tuple[str, ...]] = OrderedDict()
        self._backfill_task: asyncio.Task[None] | None = None
        self._reindex_tasks: set[asyncio.Task[None]] = set()
        self._is_indexing = False
        db.scrub_search = self.scrub
        db.prepare_search = self.prepare_session

    @property
    def is_indexing(self) -> bool:
        return self._is_indexing

    async def start(self) -> None:
        done = await self._db.get_search_meta(_BACKFILL_DONE_KEY)
        pending = await self._db.unindexed_session_batch(limit=1)
        if pending:
            self._is_indexing = True
            self._backfill_task = asyncio.create_task(
                self._backfill(), name="hypergravity-search-backfill"
            )
        elif done != "1":
            await self._db.set_search_meta(_BACKFILL_DONE_KEY, "1")

    async def close(self) -> None:
        tasks = [task for task in (self._backfill_task, *self._reindex_tasks) if task is not None]
        self._backfill_task = None
        self._reindex_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._is_indexing = False

    def _lock_for(self, root: str) -> asyncio.Lock:
        lock = self._locks.get(root)
        if lock is None:
            lock = self._locks[root] = asyncio.Lock()
        return lock

    def _remember_session(
        self, session_id: str, folders: tuple[str, ...], roots: tuple[str, ...]
    ) -> None:
        self._session_folders[session_id] = folders
        self._session_folders.move_to_end(session_id)
        self._session_roots[session_id] = roots
        self._session_roots.move_to_end(session_id)
        while len(self._session_folders) > _MOST_SESSION_CACHE:
            self._session_folders.popitem(last=False)
        while len(self._session_roots) > _MOST_SESSION_CACHE:
            self._session_roots.popitem(last=False)

    async def _root_for(self, folder: str) -> str | None:
        real = os.path.realpath(folder)
        if not os.path.isdir(real):
            return None
        cached = self._root_of.get(real)
        if cached is not None and os.path.isdir(cached):
            return cached
        code, out, _ = await run(["git", "rev-parse", "--show-toplevel"], real)
        if code == GIT_UNAVAILABLE:
            # Keep masking the project's keys during a Git update. Ask Git again next time.
            here = Path(real)
            for folder in (here, *here.parents):
                if os.path.lexists(folder / ".git"):
                    return str(folder)
            return real
        top = out.strip()
        root = os.path.realpath(top) if not code and top and os.path.isdir(top) else real
        self._root_of[real] = root
        return root

    async def refresh_folder(self, folder: str, *, force: bool = False) -> tuple[str | None, bool]:
        """Loads or refreshes `.env` values for `folder`'s project root.

        Returns `(root, learned_new_secret)`.
        """
        root = await self._root_for(folder)
        if root is None:
            return None, False
        async with self._lock_for(root):
            entry = self._projects.get(root)
            is_new_entry = entry is None
            if entry is not None and not force and not await asyncio.to_thread(_is_stale, entry):
                return root, False
            if entry is None:
                entry = self._projects[root] = _ProjectEntry(root=root)
            kept = await files_with_keys(root)
            previous_marks = {} if force else entry.file_marks
            new_marks, changed, dir_marks, complete = await asyncio.to_thread(
                _load_changed_files, root, kept.paths, previous_marks
            )
            before_count = len(entry.values._names)
            for full, text in changed:
                entry.values.learn(full, text)
            learned = not is_new_entry and len(entry.values._names) > before_count
            entry.file_marks = new_marks
            entry.dir_marks = dir_marks
            entry.dirs_complete = complete
            entry.refreshed_at = time.monotonic()
            return root, learned

    async def prepare_session(
        self,
        session_id: str,
        extra_folders: tuple[str, ...] | None = None,
        *,
        replace: bool = False,
    ) -> None:
        if replace:
            self._session_folders.pop(session_id, None)
            self._session_roots.pop(session_id, None)
            known: tuple[str, ...] | None = ()
        else:
            known = self._session_folders.get(session_id)
        if known is None:
            known = await self._db.session_folders(session_id)
        folders: list[str] = list(known)
        if extra_folders:
            for path in extra_folders:
                if path and path not in folders:
                    folders.append(path)
        roots: list[str] = []
        changed_roots: list[str] = []
        for folder in folders:
            root, learned = await self.refresh_folder(folder)
            if root is not None and root not in roots:
                roots.append(root)
            if learned and root is not None and root not in changed_roots:
                changed_roots.append(root)
        self._remember_session(session_id, tuple(folders), tuple(roots))
        for root in changed_roots:
            await self._handle_new_secrets(root)

    def scrub(self, session_id: str, text: str) -> str:
        if not text:
            return text
        roots = self._session_roots.get(session_id, ())
        values_list = [
            self._projects[root].values for root in roots if root in self._projects
        ]
        nets_out = self._nets.out_of if self._nets is not None else None
        return _apply_scrub(text, values_list, nets_out, session_id)

    def _scrub_snapshot(self, values_by_root: dict[str, Values], roots_for_session: dict[str, tuple[str, ...]]) -> Callable[[str, str], str]:
        def _clean(session_id: str, text: str) -> str:
            if not text:
                return text
            out = text
            for root in roots_for_session.get(session_id, ()):
                values = values_by_root.get(root)
                if values is not None:
                    out = values.out_of(out)
            return without_secrets(out)

        return _clean

    async def on_keys_change(self, full: str, before: env.Env, now: env.Env) -> None:
        real_full = os.path.realpath(full)
        matched_roots = [root for root in list(self._projects) if _is_under(real_full, root)]
        if not matched_roots:
            parent = os.path.dirname(real_full)
            root = await self._root_for(parent)
            if root is not None:
                matched_roots = [root]
        for root in matched_roots:
            _, learned = await self.refresh_folder(root, force=True)
            if learned or any(
                entry.value != before.value(name) for name, entry in now.last.items()
            ):
                await self._handle_new_secrets(root)

    async def on_session_restored(self, session_id: str, session: SessionSummary) -> None:
        folders = tuple(p for p in (session.workspace_path, session.copy_of) if p)
        await self.prepare_session(session_id, folders, replace=True)
        await self._reindex_sessions([(session_id, folders)])

    async def _handle_new_secrets(self, root: str) -> None:
        sessions = await self._matching_sessions(root)
        if not sessions:
            return
        if len(sessions) <= _INLINE_REINDEX_CAP:
            await self._reindex_sessions(sessions)
        else:
            task = asyncio.create_task(
                self._reindex_sessions_in_batches(sessions),
                name="hypergravity-search-reindex",
            )
            self._reindex_tasks.add(task)
            task.add_done_callback(self._reindex_tasks.discard)

    async def _matching_sessions(self, root: str) -> list[tuple[str, tuple[str, ...]]]:
        real_root = os.path.realpath(root)
        matched: list[tuple[str, tuple[str, ...]]] = []
        for sid, folders in await self._db.all_session_folders():
            if any(_is_under(os.path.realpath(folder), real_root) for folder in folders):
                matched.append((sid, folders))
        return matched

    async def reindex_project(self, root: str) -> None:
        sessions = await self._matching_sessions(root)
        if sessions:
            await self._reindex_sessions_in_batches(sessions)

    async def _reindex_sessions_in_batches(
        self, sessions: list[tuple[str, tuple[str, ...]]]
    ) -> None:
        for start in range(0, len(sessions), _BATCH_SIZE):
            await self._reindex_sessions(sessions[start : start + _BATCH_SIZE])
            await asyncio.sleep(0)

    async def _reindex_sessions(
        self,
        sessions: list[tuple[str, tuple[str, ...]]],
        *,
        only_unindexed: bool = False,
    ) -> None:
        roots_for_session: dict[str, tuple[str, ...]] = {}
        unique_roots: set[str] = set()
        for sid, folders in sessions:
            roots: list[str] = []
            for folder in folders:
                root, _ = await self.refresh_folder(folder)
                if root is not None and root not in roots:
                    roots.append(root)
                    unique_roots.add(root)
            roots_tuple = tuple(roots)
            roots_for_session[sid] = roots_tuple
            self._remember_session(sid, folders, roots_tuple)

        active_sids: list[str] = []
        batch_sids: list[str] = []
        for sid, _ in sessions:
            if self._nets is not None and self._nets.knows(sid):
                active_sids.append(sid)
            else:
                batch_sids.append(sid)

        if batch_sids:
            values_snapshot = {
                root: _snapshot_values(self._projects[root].values)
                for root in unique_roots
                if root in self._projects
            }
            scrub_fn = self._scrub_snapshot(values_snapshot, roots_for_session)
            await self._db.index_sessions_batch(
                batch_sids, scrub_fn, only_unindexed=only_unindexed
            )

        for sid in active_sids:
            await self._db.reindex_session_inline(sid, self.scrub)

    async def _backfill(self) -> None:
        try:
            after_rowid = 0
            while True:
                rows = await self._db.unindexed_session_batch(
                    after_rowid=after_rowid, limit=_BATCH_SIZE
                )
                if not rows:
                    break
                after_rowid = rows[-1][0]
                await self._reindex_sessions(
                    [(sid, folders) for _, sid, folders in rows],
                    only_unindexed=True,
                )
                await asyncio.sleep(0)
            await self._db.set_search_meta(_BACKFILL_DONE_KEY, "1")
        finally:
            self._is_indexing = False

    async def query(
        self,
        q: str,
        *,
        project: str | None = None,
        include_archived: bool = True,
        limit: int = 40,
    ) -> dict[str, Any]:
        terms = _parse_terms(q)
        if not terms:
            return {"results": [], "has_more": False, "is_indexing": self._is_indexing}

        fts = _fts_query(terms)
        target_project = os.path.realpath(project) if project else None
        results: list[dict[str, Any]] = []
        accepted_sessions: set[str] = set()
        root_by_folder: dict[str, str] = {}
        learned_roots: set[str] = set()
        chunk_size = max(128, min(256, (limit + 1) * 2))

        def _matches_project(
            sid: str, workspace_path: str, copy_of: str | None, record_json: str | None
        ) -> bool:
            if target_project is None:
                return True
            if (
                self._work is not None
                and (record := self._work.record_of(sid)) is not None
                and record.project
            ):
                return os.path.realpath(record.project) == target_project
            if record_json:
                try:
                    loaded = json.loads(record_json)
                    if (
                        isinstance(loaded, dict)
                        and isinstance(loaded.get("project"), str)
                        and loaded["project"]
                    ):
                        return os.path.realpath(loaded["project"]) == target_project
                except ValueError:
                    pass
            return os.path.realpath(copy_of or workspace_path) == target_project

        project_filter = _matches_project if target_project is not None else None
        nets_out = self._nets.out_of if self._nets is not None else None
        stream = self._db.iter_search_candidates(
            fts,
            include_archived=include_archived,
            chunk_size=chunk_size,
            accepted_sessions=accepted_sessions,
            project_filter=project_filter,
        )
        async with aclosing(stream) as chunks:
            async for candidates, sessions, messages, work_by_id in chunks:
                needed_folders = {
                    folder
                    for sid, _, _, _ in candidates
                    if (session := sessions.get(sid)) is not None
                    for folder in (session.workspace_path, session.copy_of)
                    if folder and folder not in root_by_folder
                }
                for folder in needed_folders:
                    root, learned = await self.refresh_folder(folder)
                    if root is not None:
                        root_by_folder[folder] = root
                    if learned and root is not None:
                        learned_roots.add(root)

                for sid, kind, source_id, _ in candidates:
                    if sid in accepted_sessions:
                        continue
                    session = sessions.get(sid)
                    if session is None:
                        continue
                    roots: list[str] = []
                    for folder in (session.workspace_path, session.copy_of):
                        if folder and (root := root_by_folder.get(folder)) and root not in roots:
                            roots.append(root)
                    values_list = [
                        self._projects[root].values for root in roots if root in self._projects
                    ]
                    values_and_nets = lambda text, vl=values_list, no=nets_out, s=sid: _apply_values_and_nets(
                        text, vl, no, s
                    )
                    scrub_fn = lambda text, van=values_and_nets: (
                        without_secrets(van(text)) if text else text
                    )
                    match = self._verify_hit(
                        kind,
                        source_id,
                        session,
                        messages.get(source_id),
                        work_by_id.get(sid),
                        terms,
                        scrub_fn,
                    )
                    if match is None:
                        continue
                    accepted_sessions.add(sid)
                    shown = self._session_summary(session, scrub_fn, values_and_nets)
                    results.append({"session": shown, "match": match})
                    if len(results) > limit:
                        break
                if len(results) > limit:
                    break

        for root in learned_roots:
            await self._handle_new_secrets(root)

        has_more = len(results) > limit
        return {
            "results": results[:limit],
            "has_more": has_more,
            "is_indexing": self._is_indexing,
        }

    def _session_summary(
        self,
        session: SessionSummary,
        scrub_fn: Callable[[str], str],
        values_and_nets: Callable[[str], str],
    ) -> dict[str, Any]:
        shown = session
        if self._agent is not None:
            shown = self._agent.with_status(shown)
        if self._work is not None:
            shown = self._work.with_work(shown)
        return _scrub_payload(shown.model_dump(), scrub_fn, values_and_nets)

    def _verify_hit(
        self,
        kind: str,
        source_id: str,
        session: SessionSummary,
        msg_row: tuple[str, str, str] | None,
        record_json: str | None,
        terms: list[str],
        scrub_fn: Callable[[str], str],
    ) -> dict[str, Any] | None:
        if kind == "message":
            if msg_row is None or msg_row[1] not in ("user", "assistant"):
                return None
            collapsed = " ".join(scrub_fn(msg_row[2]).split())
            if not collapsed:
                return None
            folded, starts, ends = _fold_with_spans(collapsed)
            first_span: tuple[int, int] | None = None
            for term in terms:
                found = _find_term_in_folded(folded, term)
                if found is None:
                    return None
                if first_span is None:
                    first_span = found
            assert first_span is not None
            fs, fe = first_span
            orig_start = starts[fs]
            orig_end = ends[fe - 1]
            while orig_end < len(collapsed) and unicodedata.category(collapsed[orig_end]) == "Mn":
                orig_end += 1
            snippet, at = _make_snippet(collapsed, (orig_start, orig_end))
            return {"in": "message", "text": snippet, "at": at, "message_id": source_id}

        title = " ".join(scrub_fn(session.title).split())
        entries: list[tuple[str, str]] = [("title", title)] if title else []
        for field_kind, value in _meta_fields(session, record_json):
            cleaned = " ".join(scrub_fn(value).split())
            if cleaned:
                entries.append((field_kind, cleaned))
        if not entries:
            return None

        folded_entries = [(field_kind, text, _fold(text)) for field_kind, text in entries]
        matched_entry: tuple[str, str, str] | None = None
        for term in terms:
            hit = next(
                (item for item in folded_entries if _find_term_in_folded(item[2], term) is not None),
                None,
            )
            if hit is None:
                return None
            if matched_entry is None:
                matched_entry = hit

        assert matched_entry is not None
        field_kind, text, _ = matched_entry
        span = _find_span(text, terms[0])
        if span is None:
            for term in terms[1:]:
                span = _find_span(text, term)
                if span is not None:
                    break
        if span is None:
            return None
        snippet, at = _make_snippet(text, span)
        return {"in": field_kind, "text": snippet, "at": at, "message_id": None}


def register_search_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    @app.get("/api/sessions/search", dependencies=[Depends(require_auth), allow("look")])
    async def search_sessions(
        request: Request,
        response: Response,
        q: str = Query(default="", max_length=_MAX_QUERY_LEN),
        project: str | None = Query(default=None, max_length=4096),
        include_archived: bool = Query(default=True),
        limit: int = Query(default=40, ge=1, le=100),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        search: SearchIndex = request.app.state.search
        return await search.query(
            q,
            project=project,
            include_archived=include_archived,
            limit=limit,
        )
