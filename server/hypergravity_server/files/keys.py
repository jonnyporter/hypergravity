"""The page with the names and values of a project: what is there, what is missing, and changes that also go into
its copies. A value leaves here only when a person asks for that one."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .. import words
from ..db import Database
from ..git_run import ask
from ..git_work import is_our_copy
from . import disk, env
from . import text as texts
from .finding import project_folder
from .hiding import looks_like_env
from .pages import Files, Place
from .reads import Reads, reads_of
from .saving import in_bytes, version_of
from .spots import Refused, Spot, find, relative, true_folder
from .where import LARGEST, clone, files_with_keys, keep_out_of_git, made_from, projects_of

PROJECT = "project"

_TRIES = 8
# So old may be what was found in the code.
_FRESH = 4.0
# So long a page waits for more of it. Whoever asks again while we still look can wait longer.
_PATIENCE, _PATIENCE_AGAIN = 0.4, 2.0
# Given what is there now: the values that it should have, and the names that go.
What = Callable[[env.Env], tuple[dict[str, str], list[str]]]


logger = logging.getLogger(__name__)

@dataclass
class _Known:
    """What was found in the code of a folder, and the search that is under way."""

    reads: Reads = field(default_factory=Reads)
    at: float = 0.0
    search: asyncio.Task[None] | None = None


@dataclass(frozen=True)
class _Sheet:
    spot: Spot
    text: str
    shape: texts.Shape
    found: disk.Found
    env: env.Env


class Keys:
    def __init__(self, files: Files, database: Database) -> None:
        self._files, self._db = files, database
        self._known: dict[str, _Known] = {}
        self.on_change: Callable[[str, env.Env, env.Env], Awaitable[None]] | None = None

    async def close(self) -> None:
        searches = [known.search for known in self._known.values() if known.search is not None]
        for search in searches:
            search.cancel()
        await asyncio.gather(*searches, return_exceptions=True)

    # What is there

    async def page(self, place: Place, *, patience: float = _PATIENCE) -> dict[str, Any]:
        root = await asyncio.to_thread(project_folder, place)
        kept, (reads, is_searching), others = await asyncio.gather(
            files_with_keys(root), self._reads(root, patience), self._others(place, root)
        )
        kept = await keep_out_of_git(root, kept)
        paths = kept.paths
        public = await self._public(root, kept.examples)
        sheets, problems = await asyncio.to_thread(_sheets, root, [*paths, *kept.examples])
        if _is_copy(place):
            others = [(id, other) for id, other in others if id == PROJECT]
        elsewhere = await asyncio.to_thread(_sheets_of_others, others, paths)
        projects = kept.projects
        if not kept.has_git:
            read_in = [read.path for read in reads.needed.values()]
            projects = {**await asyncio.to_thread(projects_of, root, read_in), **projects}
        files = [
            {
                "path": path,
                "version": _version(sheets[path].found.data) if path in sheets else None,
                "names": _names(sheets[path], public.get(path, {}), elsewhere.get(path, {})) if path in sheets else [],
                "odd_lines": sheets[path].env.odd_lines if path in sheets else [],
                "can_write": path in sheets and sheets[path].found.can_write,
                "problem": problems.get(path),
                # Where there is no Git at all, no commit can take it along either.
                "is_ignored": path in kept.left_out or not (kept.has_git or path in projects),
                "is_in_git": path in kept.in_git,
                "project": projects.get(path),
            }
            for path in paths
        ]
        # The folder's own ones. What the projects in it have is not offered here.
        own = [path for path in kept.examples if path not in projects]
        free = [path for path in own if path in sheets and not _is_made(path, paths)]
        return {
            "files": files,
            "missing": _missing(sheets, paths, kept.examples, reads, elsewhere, projects),
            "is_searching": is_searching,
            "example": next(iter([*free, *own]), None),
            "can_make": bool(free),
            "is_in_copy": _is_copy(place),
        }

    async def show(self, place: Place, path: str, name: str) -> str:
        """One value, because a person wants to see or copy it."""
        await asyncio.to_thread(project_folder, place)
        value = (await asyncio.to_thread(_sheet, place.folder, path)).env.value(name)
        if value is None:
            raise Refused(404, words.NO_SUCH_KEY)
        return value

    async def seen_in(self, folder: str, name: str) -> dict[str, Any] | None:
        """Where the code reads it. Only what we have found ourselves."""
        reads, _ = await self._reads(await asyncio.to_thread(true_folder, folder), 3.0)
        read = reads.anywhere.get(name)
        return {"path": read.path, "line": read.line} if read else None

    async def _reads(self, root: str, patience: float) -> tuple[Reads, bool]:
        """What the code reads, and whether we are still looking."""
        known = self._known.setdefault(root, _Known())
        if known.search is not None:
            patience = patience and max(patience, _PATIENCE_AGAIN)
        elif time.monotonic() - known.at > _FRESH:

            async def search() -> None:
                try:
                    known.reads, known.at = await reads_of(root), time.monotonic()
                finally:
                    known.search = None

            known.search = asyncio.create_task(search())
        if known.search is not None and patience:
            await asyncio.wait([known.search], timeout=patience)
        return known.reads, known.search is not None

    @staticmethod
    async def _public(root: str, examples: list[str]) -> dict[str, dict[str, env.Entry]]:
        """What stands in an example in Git is known to everybody who has the project. By the file it is for."""
        texts_of = await asyncio.gather(*(ask(root, "show", f"HEAD:./{path}") for path in examples))
        found: dict[str, dict[str, env.Entry]] = {}
        for path, text in zip(examples, texts_of, strict=True):
            if text and len(text) <= LARGEST and (made := made_from(path)):
                found[made] = env.read(texts.as_sent(text)).last
        return found

    # Changing

    async def save(
        self, place: Place, path: str, given: Mapping[str, str], *, remove: Iterable[str] = (),
        take: Mapping[str, str] | None = None, everywhere: Iterable[str] = (), only_new: bool = False,
    ) -> dict[str, Any]:  # fmt: skip
        """`take` names other places that have the value: the project, or a session with a copy."""
        values = {name: env.as_given(name, value) for name, value in given.items()}
        if take:
            values |= await self._taken(place, path, take)

        def may(known: env.Env, name: str) -> bool:
            if name not in known.last and not env.may_be_new(name):
                raise Refused(400, words.NOT_A_NAME_FOR_KEYS)
            return not only_new or known.value(name) in (None, values[name])

        return await self._put_in(place, path, values, list(remove), may, everywhere)

    async def paste(self, place: Place, path: str, text: str, replaces: Iterable[str]) -> dict[str, Any]:
        """Many lines at once. What would change a value, or how programs start, is only named at first."""
        found, allowed = env.read(texts.as_sent(text)), set(replaces)
        values = {name: env.as_given(name, entry.value) for name, entry in found.last.items()}

        def may(known: env.Env, name: str) -> bool:
            before = known.value(name)
            return name in allowed or before == values[name] or (before is None and not env.is_risky(name))

        return {**await self._put_in(place, path, values, [], may, ()), "odd_lines": found.odd_lines}

    async def make(self, place: Place, example: str | None) -> dict[str, Any]:
        """A file from its example. Names that change how programs start stay out, and are missing then."""
        root = await asyncio.to_thread(project_folder, place)
        kept = await files_with_keys(root)
        some = [path for path in kept.examples if example in (None, path)]
        path = next((path for path in some if not _is_made(path, kept.paths)), None)
        if path is None:
            raise Refused(400 if some else 404, words.NAME_IS_TAKEN if some else words.NO_SUCH_FILE)
        sheet = await asyncio.to_thread(_sheet, root, path, is_example=True)
        values = {name: entry.value for name, entry in sheet.env.last.items() if not env.is_risky(name)}
        try:
            text = env.change(sheet.text, {}, [name for name in sheet.env.last if name not in values])
        except env.CannotWrite as exc:
            raise Refused(400, words.KEYS_NEED_THE_TEXT) from exc
        made = made_from(path) or ".env"
        spot = await asyncio.to_thread(disk.room_for, root, made)
        async with self._files.lock(spot.full):
            data = in_bytes(text, sheet.shape, text)
            stamp = await asyncio.to_thread(disk.make, spot, data, is_private=True)
            await self._files.was_written(place, spot, None, _version(data), stamp, is_here=True)
        await keep_out_of_git(root, await files_with_keys(root))
        also_in = await self._spread(place, spot, env.Env([], []), env.read(text), ())
        return {
            "saved": list(values), "would_change": [], "also_in": also_in, "env": await self.page(place, patience=0)
        }  # fmt: skip

    async def _put_in(
        self, place: Place, path: str, values: dict[str, str], remove: list[str],
        may: Callable[[env.Env, str], bool], everywhere: Iterable[str],
    ) -> dict[str, Any]:  # fmt: skip
        root = await asyncio.to_thread(project_folder, place)
        saved: list[str] = []

        def what(known: env.Env) -> tuple[dict[str, str], list[str]]:
            saved[:] = [name for name in values if may(known, name)]
            return {name: values[name] for name in saved}, [name for name in remove if name in known.last]

        spot, before, now, was_made = await self._change(place, path, what)
        if was_made:
            await keep_out_of_git(root, await files_with_keys(root))
        also_in = await self._spread(place, spot, before, now, everywhere)
        return {
            "saved": saved,
            "would_change": [name for name in values if name not in saved],
            "also_in": also_in,
            "env": await self.page(place, patience=0),
        }

    async def _change(
        self, place: Place, path: str, what: What, *, is_here: bool = True
    ) -> tuple[Spot, env.Env, env.Env, bool]:
        """Reads it, changes it and puts it in its place, again when somebody has written in between. Says what was
        in there before and what is now, and whether the file is a new one."""

        def write(spot: Spot) -> tuple[env.Env, env.Env, tuple[str | None, str, disk.Stamp] | None]:
            for _ in range(_TRIES):
                in_shell = env.is_shell(spot.path)
                sheet = _sheet(place.folder, path) if os.path.lexists(spot.full) else None
                before = sheet.env if sheet else env.Env([], [])
                text, shape = (sheet.text, sheet.shape) if sheet else ("", texts.Shape())
                values, remove = what(before)
                try:
                    after = env.change(text, values, remove, in_shell=in_shell)
                except env.CannotWrite as exc:
                    raise Refused(400, words.KEYS_NEED_THE_TEXT) from exc
                if after == text:
                    return before, before, None
                data, now = in_bytes(after, shape, text), env.read(after, in_shell=in_shell)
                if sheet is None:
                    return before, now, (None, _version(data), disk.make(spot, data, is_private=True))
                if not sheet.found.can_write:
                    raise Refused(403, words.FILE_NOT_ALLOWED)
                try:
                    stamp = disk.replace(spot, data, sheet.found)
                except disk.Changed:
                    continue
                return before, now, (_version(sheet.found.data), _version(data), stamp)
            raise Refused(503, words.SOMEBODY_ELSE_WRITES)

        spot = await asyncio.to_thread(_room, place.folder, path, may_make=is_here)
        async with self._files.lock(spot.full):
            before, now, written = await asyncio.to_thread(write, spot)
            if written is not None:
                await self._files.was_written(place, spot, *written, is_here=is_here)
                await self._tell(spot.full, before, now)
        return spot, before, now, written is not None and written[0] is None

    async def _tell(self, full: str, before: env.Env, now: env.Env) -> None:
        """The file is written already, so what goes wrong here must not look like a save that failed."""
        if self.on_change is None:
            return
        try:
            await self.on_change(full, before, now)
        except Exception as exc:
            logger.warning("Could not note a change by the person: %s", type(exc).__name__)

    # Copies

    async def _taken(self, place: Place, path: str, take: Mapping[str, str]) -> dict[str, str]:
        others = dict(await self._others(place, await asyncio.to_thread(true_folder, place.folder)))
        found: dict[str, str] = {}
        for name, where in take.items():
            other = others.get(where)
            value = (await asyncio.to_thread(_sheet, other.folder, path)).env.value(name) if other else None
            if value is None:
                raise Refused(404, words.NO_SUCH_KEY)
            found[name] = value
        return found

    async def _spread(
        self, place: Place, spot: Spot, before: env.Env, now: env.Env, everywhere: Iterable[str]
    ) -> list[str]:
        """A change in the project goes into all copies in which the same stood. One in a copy stays there, unless
        a person wants it everywhere. Says where it went."""
        values: dict[str, str] = {}
        gone: list[str] = []
        if not _is_copy(place):
            values = {name: entry.value for name, entry in now.last.items() if entry.value != before.value(name)}
            gone = [name for name in before.last if name not in now.last]
        wanted = {name: now.last[name].value for name in everywhere if name in now.last}
        if not (values or gone or wanted):
            return []

        def what(known: env.Env) -> tuple[dict[str, str], list[str]]:
            def is_same(name: str) -> bool:
                return known.value(name) == before.value(name)

            same = {name: value for name, value in values.items() if is_same(name)}
            return same | wanted, [name for name in gone if is_same(name)]

        before_for_clone = (
            env.Env([entry for entry in before.entries if entry.name not in wanted], []) if wanted else before
        )
        went: list[str] = []
        for name, other in await self._others(place, spot.root):
            try:
                if await asyncio.to_thread(clone, spot.root, other.folder, spot.path):
                    cloned = await asyncio.to_thread(find, other.folder, spot.path, follows=False)
                    await self._tell(cloned.full, before_for_clone, now)
                    went.append(name)
                    continue
                _, had, has, _ = await self._change(other, spot.path, what, is_here=False)
                if had is not has:
                    went.append(name)
            except Refused:
                continue  # Its folder is not there, or nobody may write in it.
        return went

    async def _others(self, place: Place, root: str) -> list[tuple[str, Place]]:
        """The same folder in the project and in its copies, but not the one that somebody looks at."""
        sessions = [session for session in await self._db.list_sessions() if session.is_in_copy and session.copy_of]
        original = place.session.copy_of if place.session is not None and place.session.is_in_copy else root

        def look() -> list[tuple[str, Place]]:
            top, here = _top_of(os.path.realpath(original or root)), _top_of(root)
            if top is None or here is None:
                return []
            inside = relative(root, here)
            found, seen = [], {root}
            for session in [None, *sessions]:
                if session is None:
                    folder = os.path.join(top, inside)
                elif _top_of(os.path.realpath(session.copy_of or "")) == top and is_our_copy(session.workspace_path):
                    copy = _top_of(os.path.realpath(session.workspace_path))
                    if copy is None or not is_our_copy(copy):
                        continue
                    folder = os.path.join(copy, inside)
                else:
                    continue
                folder = os.path.realpath(folder)
                if folder not in seen and os.path.isdir(folder):
                    seen.add(folder)
                    found.append((session.id if session else PROJECT, Place(folder, session)))
            return found

        return await asyncio.to_thread(look)


def _room(folder: str, path: str, *, may_make: bool) -> Spot:
    """Where a file with values is, or where a new one goes."""
    try:
        spot = find(folder, path)
        is_there = os.path.lexists(spot.full)
    except Refused as exc:
        if exc.status != 404 or not may_make:
            raise
        is_there = False
    if is_there:
        return spot
    if not may_make or not looks_like_env(path):
        raise Refused(404, words.NO_SUCH_FILE)
    return disk.room_for(folder, path)


def _sheet(folder: str, path: str, *, is_example: bool = False) -> _Sheet:
    spot = find(folder, path)
    if not is_example and not looks_like_env(path) and not looks_like_env(spot.path):
        raise Refused(404, words.NO_SUCH_FILE)
    found = disk.read(spot, LARGEST)
    if found.data is None:
        raise Refused(400, words.NO_NAMES_IN_THERE)
    try:
        text, shape = texts.read(found.data)
    except texts.NotText as exc:
        raise Refused(400, words.NO_NAMES_IN_THERE) from exc
    return _Sheet(spot, text, shape, found, env.read(text, in_shell=env.is_shell(spot.path)))


def _sheets(root: str, paths: list[str]) -> tuple[dict[str, _Sheet], dict[str, str]]:
    """What is in each file, and why not when nobody can say."""
    sheets: dict[str, _Sheet] = {}
    problems: dict[str, str] = {}
    for path in paths:
        try:
            sheets[path] = _sheet(root, path, is_example=True)
        except Refused as exc:
            problems[path] = exc.detail
    return sheets, problems


def _sheets_of_others(others: list[tuple[str, Place]], paths: list[str]) -> dict[str, dict[str, env.Env]]:
    """What the project and the sessions have in the same files."""
    found: dict[str, dict[str, env.Env]] = {}
    for id, other in others:
        for path, sheet in _sheets(other.folder, [path for path in paths or [".env"]])[0].items():
            found.setdefault(path, {})[id] = sheet.env
    return found


def _version(data: bytes | None) -> str:
    return version_of(data or b"", is_secret=True)


def _is_copy(place: Place) -> bool:
    return place.session is not None and place.session.is_in_copy


def _top_of(folder: str) -> str | None:
    """The folder of the repository, or of a copy of it."""
    while not os.path.lexists(os.path.join(folder, ".git")):
        if folder == os.path.dirname(folder):
            return None
        folder = os.path.dirname(folder)
    return folder


# What the page says


def _names(sheet: _Sheet, public: dict[str, env.Entry], others: dict[str, env.Env]) -> list[dict[str, Any]]:
    found = []
    for name, entry in sheet.env.last.items():
        example = public.get(name)
        is_open = env.is_harmless(name, entry.value) or (example is not None and example.value == entry.value)
        found.append({
            "name": name,
            "value": entry.value if is_open or not entry.value else None,
            "is_empty": entry.value == "",
            "line": entry.line,
            "note": entry.note or (example.note if example else ""),
            "is_risky": env.is_risky(name),
            "is_public": env.is_public(name, entry.value),
            "is_twice": name in sheet.env.twice,
            "has_unseen": bool(texts.unseen(entry.value)),
            "differs_in": [id for id, other in others.items() if other.value(name) not in (None, entry.value)],
        })  # fmt: skip
    return found


def _is_made(example: str, paths: list[str]) -> bool:
    """Whether there is what it is an example of, or another file with values next to it."""
    return any(os.path.dirname(path) == os.path.dirname(example) for path in paths)


def _missing(
    sheets: dict[str, _Sheet], paths: list[str], examples: list[str], reads: Reads,
    elsewhere: dict[str, dict[str, env.Env]], projects: dict[str, str] | None = None,
) -> list[dict[str, Any]]:  # fmt: skip
    """What an example names, what the code cannot do without, and what only the project or a copy has.
    A project further down stands for itself: `projects` says which files are its own."""
    projects = projects or {}
    tops = set(projects.values())
    set_in: dict[str, set[str]] = {}
    for path in paths:
        if path in sheets:
            set_in.setdefault(os.path.dirname(path), set()).update(sheets[path].env.last)
    found: dict[tuple[str, str], dict[str, Any]] = {}

    def add(name: str, into: str, why: str, path: str, line: int, note: str) -> None:
        if (into, name) not in found:
            has = [id for id, other in elsewhere.get(into, {}).items() if name in other.last]
            found[into, name] = {
                "name": name, "into": into, "why": why, "path": path, "line": line, "note": note,
                "is_risky": env.is_risky(name), "from": has[0] if has else None, "project": projects.get(path),
            }  # fmt: skip

    def into(folder: str) -> str:
        """The file with values that belongs to a folder, or to one above it."""
        while True:
            made = [made for path in examples if os.path.dirname(path) == folder and (made := made_from(path))]
            usual = [f"{folder}/{name}" if folder and "/" not in name else name for name in (".env", ".env.local", *made)]
            if there := next((path for path in usual if path in paths), None):
                return there
            if made or not folder or folder in set_in or folder in tops:
                return made[0] if made and folder not in set_in else usual[0]
            folder = os.path.dirname(folder)

    for path in examples:
        folder = above = os.path.dirname(path)
        has = set(set_in.get(folder, ()))
        while above and above not in tops:
            above = os.path.dirname(above)
            has |= set_in.get(above, set())
        for name, entry in sheets[path].env.last.items() if path in sheets else ():
            if name not in has:
                add(name, into(folder), "example", path, entry.line, entry.note)
    known: dict[str | None, set[str]] = {}
    for path in [*paths, *examples]:
        if path in sheets:
            known.setdefault(projects.get(path), set()).update(sheets[path].env.last)
    for name, read in reads.needed.items():
        if name not in known.get(projects.get(read.path), ()):
            add(name, into(os.path.dirname(read.path)), "code", read.path, read.line, "")
    for path, others in elsewhere.items():
        for other in others.values():
            for name, entry in other.last.items():
                if name not in set_in.get(os.path.dirname(path), ()):
                    add(name, path, "copy", path, entry.line, entry.note)
    return list(found.values())
