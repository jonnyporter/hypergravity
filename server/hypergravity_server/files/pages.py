"""Files that a person has open: reads them, saves next to others who write, and tells every page what changed."""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from weakref import WeakValueDictionary

from .. import git_work, words
from ..agent import AgentRunner, SessionBroadcaster
from ..agents.catalog import AGENT_NAMES
from ..git_run import ask, run
from ..models import SessionSummary
from ..work_keeper import WorkKeeper
from . import disk
from . import text as texts
from .merge import changes, marks, merge
from .spots import Refused, Spot, find, true_folder
from .watching import Watcher

Kind = Literal["text", "env", "secret", "picture", "binary", "large"]
By = Literal["agent", "person", "else"]

_MOST_TO_CHANGE = 2 * 1024 * 1024
_MOST_TO_LOOK_AT = 5 * 1024 * 1024
_MOST_KEPT = 64 * 1024 * 1024
_MOST_WATCHED = 100
_MOST_DELETED = 20
# Somebody who writes all the time gets this many tries before we say so.
_TRIES = 12
# A program that writes several times in a row is one change. It is told once nothing has come for this long,
# and at the latest after the second time. A page that is open shows it within 300 ms.
_QUIET, _AT_THE_LATEST = 0.03, 0.12
# Some programs delete a file and then write it again.
_COMES_BACK = 0.15
# A tree without files. Git knows it everywhere, under this name.
_NOTHING = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_PICTURES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".heif", ".bmp", ".tif", ".tiff", ".ico", ".icns", ".avif",
}  # fmt: skip


@dataclass(frozen=True)
class Place:
    """The folder that the paths of an app are in."""

    folder: str
    session: SessionSummary | None = None
    # It belongs to no project. Somebody has opened a file from Finder.
    is_alone: bool = False

    @property
    def told(self) -> dict[str, str]:
        return {"session": self.session.id} if self.session else {"project": self.folder}


def kind_of(*names: str) -> Kind:
    if any(git_work.looks_like_env(name) for name in names):
        return "env"
    if any(git_work.looks_secret(name) for name in names):
        return "secret"
    return "picture" if os.path.splitext(names[-1])[1].lower() in _PICTURES else "text"


def version_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:32]


@dataclass(frozen=True)
class _Given:
    text: str
    # What the folder was on when it was given out. Empty without a branch, `None` without Git.
    branch: str | None


class _Versions:
    """The texts that were given out, so that a save can say what it is based on. The oldest ones go."""

    def __init__(self) -> None:
        self._kept: OrderedDict[tuple[str, str], _Given] = OrderedDict()
        self._size = 0

    def keep(self, file: str, version: str, text: str, branch: str | None) -> None:
        if old := self._kept.pop((file, version), None):
            self._size -= sys.getsizeof(old.text)
        self._kept[(file, version)] = _Given(text, branch)
        self._size += sys.getsizeof(text)
        while self._size > _MOST_KEPT and len(self._kept) > 1:
            self._size -= sys.getsizeof(self._kept.popitem(last=False)[1].text)

    def get(self, file: str, version: str | None) -> _Given | None:
        return self._kept.get((file, version or ""))


@dataclass
class _Page:
    place: Place
    # As the app asked for it, and the folder its answers are in.
    path: str
    root: str


@dataclass
class _Watched:
    spot: Spot
    is_secret: bool
    git_dir: str | None = None
    branch: str | None = None
    # Without a version it is not there.
    version: str | None = None
    stamp: disk.Stamp | None = None
    pages: dict[str, _Page] = field(default_factory=dict)
    # A change that nobody was told about yet: since when, and which runs were under way then.
    since: float | None = None
    timer: asyncio.TimerHandle | None = None
    runs: set[str] = field(default_factory=set)
    # It was not there a moment ago, and this is where it went.
    is_missing: bool = False
    went_to: str | None = None


@dataclass
class _Saved:
    state: Literal["done", "clash", "base_needed"]
    version: str = ""
    text: str = ""
    # What stood there before, and whether somebody else had written since.
    theirs: str = ""
    was_changed: bool = False
    places: list[dict[str, list[int]]] = field(default_factory=list)
    stamp: disk.Stamp | None = None


@dataclass
class _Deleted:
    spot: Spot
    # Still open, so its content is there whatever happens in the Trash. For a link: what it led to.
    file: int | None
    is_folder: bool = False
    led_to: str | None = None


class Files:
    def __init__(self, agent: AgentRunner, keeper: WorkKeeper) -> None:
        self._agent, self._keeper = agent, keeper
        self._versions = _Versions()
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._out = SessionBroadcaster()
        self._watched: dict[str, _Watched] = {}
        self._watcher = Watcher(self._heard)
        self._branch_timers: dict[str, asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._deleted: OrderedDict[str, _Deleted] = OrderedDict()
        # When each file was opened the last time, for each folder.
        self.opened: dict[str, dict[str, float]] = {}

    async def close(self) -> None:
        for file in self._watched.values():
            if file.timer:
                file.timer.cancel()
        for timer in self._branch_timers.values():
            timer.cancel()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._watched.clear()
        self._watcher.close()
        self._out.close_all()
        while self._deleted:
            self._forget(self._deleted.popitem()[1])

    # One file

    async def open(self, place: Place, path: str, *, as_text: bool = False, may_see: bool = False) -> dict[str, Any]:
        spot = await asyncio.to_thread(find, place.folder, path)
        kind = kind_of(path, spot.path)
        is_secret = kind in ("env", "secret")
        if is_secret and as_text and not may_see:
            raise Refused(403, words.KEYS_NEED_A_SAFE_WAY)
        found, git_dir = await asyncio.gather(
            asyncio.to_thread(disk.read, spot, 0 if kind == "picture" else _MOST_TO_LOOK_AT), _git_dir_of(spot)
        )
        branch = _branch(git_dir) if git_dir else None
        text, line_end, why_not = None, None, None
        if kind == "picture":
            why_not = "binary"
        elif found.data is None:
            kind = why_not = "large"
        else:
            try:
                text, shape = texts.read(found.data)
                line_end = shape.line_end
            except texts.NotText as problem:
                why_not = problem.why
                if problem.why == "binary":
                    kind = "binary"
                elif not is_secret:
                    # To look at only, because writing it would change the letters that we do not know.
                    text = texts.as_sent(found.data.decode("utf-8", "replace"))
            if why_not is None and found.size > _MOST_TO_CHANGE:
                why_not = "large"
        if why_not is None and not found.can_write:
            why_not = "read_only"
        version = version_of(found.data if found.data is not None else repr(found.stamp).encode())
        if text is not None and why_not is None and not is_secret:
            self._versions.keep(spot.full, version, text, branch)
        self.opened.setdefault(spot.root, {})[spot.path] = time.time()
        (is_in_git, is_ignored), told = await asyncio.gather(
            _known_to_git(spot, git_dir), self._marks(place, spot, None if is_secret else text)
        )
        return {
            "path": spot.path,
            "kind": kind,
            "text": text if not is_secret or as_text else None,
            "version": version,
            "can_write": why_not is None,
            "why_not": "alone" if why_not is None and place.is_alone else why_not,
            "size": found.size,
            "line_end": line_end,
            "is_in_copy": place.session is not None and place.session.is_in_copy,
            "is_ignored": is_ignored,
            "is_in_git": is_in_git,
            "branch": branch or None,
            "marks": told,
            "unseen": texts.unseen(text) if text and (not is_secret or as_text) else [],
        }

    async def save(
        self, place: Place, path: str, sent: str, based_on: str | None, base: str | None, *, may_see: bool = False
    ) -> dict[str, Any]:
        spot = await asyncio.to_thread(find, place.folder, path)
        is_secret = kind_of(path, spot.path) in ("env", "secret")
        if is_secret and not may_see:
            raise Refused(403, words.KEYS_NEED_A_SAFE_WAY)
        mine = texts.as_sent(sent)
        async with self._lock(spot.full):
            git_dir = await _git_dir_of(spot)
            given = self._versions.get(spot.full, based_on)
            common = texts.as_sent(base) if base is not None else given.text if given else None
            for _ in range(_TRIES):
                branch = None
                if git_dir:
                    await _until_git_is_done(git_dir)
                    branch = _branch(git_dir)
                    if given is not None and given.branch != branch:
                        return {"state": "other_branch", "branch": branch or None}
                runs = self._runs_in(spot.full)
                try:
                    saved = await asyncio.to_thread(_bring_in, spot, mine, common, based_on)
                    break
                except disk.Changed:
                    continue
            else:
                raise Refused(503, words.SOMEBODY_ELSE_WRITES)
            if saved.state == "base_needed":
                return {"state": "base_needed"}
            if not is_secret:
                self._versions.keep(spot.full, saved.version, saved.text, branch)
            if saved.state == "clash":
                return {"state": "clash", "theirs": saved.text, "version": saved.version, "places": saved.places}
            told = await self._marks(place, spot, None if is_secret else saved.text)
            if file := self._watched.get(spot.full):
                await self._tell_changed(file, saved.version, saved.stamp, saved.text, "person", None)
        answer = {"state": "saved", "version": saved.version, "marks": told}
        if pieces := changes(sent.split("\n"), saved.text.split("\n")):
            who = (await self._by(runs))[1] if saved.was_changed else None
            answer |= {"state": "merged", "changes": pieces, "who": who}
        return answer

    async def new(self, place: Place, path: str, text: str, *, is_folder: bool) -> dict[str, Any]:
        def make() -> Spot:
            spot = disk.room_for(place.folder, path)
            if is_folder:
                disk.make_folder(spot)
                return spot
            data = _in_bytes(texts.as_sent(text), texts.Shape(), "")
            disk.make(spot, data, is_private=kind_of(spot.path) in ("env", "secret"))
            return spot

        spot = await asyncio.to_thread(make)
        return {"path": spot.path}

    async def rename(self, place: Place, path: str, to: str) -> dict[str, Any]:
        def move() -> Spot:
            spot = find(place.folder, path, follows=False)
            if not spot.path or not os.path.lexists(spot.full):
                raise Refused(404, words.NO_SUCH_FILE)
            other = disk.room_for(place.folder, to)
            if other.full.startswith(spot.full + "/"):
                raise Refused(400, words.NAME_DOES_NOT_WORK)
            disk.move(spot, other)
            return other

        return {"path": (await asyncio.to_thread(move)).path}

    async def delete(self, place: Place, path: str) -> dict[str, Any]:
        """Into the Trash. Whoever takes it back gets it from here, also when the Trash was emptied since."""

        def take() -> _Deleted:
            spot = find(place.folder, path, follows=False)
            if not spot.path or not os.path.lexists(spot.full):
                raise Refused(404, words.NO_SUCH_FILE)
            if os.path.islink(spot.full):
                return _Deleted(spot, None, led_to=os.readlink(spot.full))
            is_folder = os.path.isdir(spot.full)
            how = os.O_EVTONLY if is_folder else os.O_RDONLY
            try:
                return _Deleted(spot, os.open(spot.full, how | os.O_NONBLOCK | os.O_NOFOLLOW), is_folder)
            except OSError as exc:
                raise Refused(403, words.FILE_NOT_ALLOWED) from exc

        taken = await asyncio.to_thread(take)
        if not await git_work.to_trash(taken.spot.full):
            self._forget(taken)
            raise Refused(403, words.FILE_NOT_ALLOWED)
        name = uuid.uuid4().hex
        self._deleted[name] = taken
        while len(self._deleted) > _MOST_DELETED:
            self._forget(self._deleted.popitem(last=False)[1])
        return {"undo": name}

    async def undo(self, name: str) -> dict[str, Any]:
        taken = self._deleted.get(name)
        if taken is None:
            raise Refused(404, words.CANNOT_UNDO)
        try:
            await asyncio.to_thread(
                disk.put_back, taken.file, taken.spot, is_folder=taken.is_folder, led_to=taken.led_to
            )
        except Refused as exc:
            raise exc if exc.status == 400 else Refused(404, words.CANNOT_UNDO) from exc
        self._forget(self._deleted.pop(name))
        return {"path": taken.spot.path}

    def _forget(self, taken: _Deleted) -> None:
        if taken.file is not None:
            os.close(taken.file)

    # Pages that are open

    def connect(self, socket: Any) -> str:
        page = uuid.uuid4().hex
        self._out.connect(page, socket)
        return page

    def disconnect(self, page: str, socket: Any) -> None:
        self._out.disconnect(page, socket)
        for file in self._watched.values():
            file.pages.pop(page, None)
        self._let_go()

    async def watch(self, page: str, wanted: list[tuple[Place, str, str | None]]) -> None:
        """Everything that a page shows, each time that changes."""
        kept = set()
        for place, path, version in wanted[:_MOST_WATCHED]:
            try:
                spot = await asyncio.to_thread(find, place.folder, path)
            except Refused:
                await self._out.broadcast(page, {"type": "gone", **place.told, "path": path, "to": None})
                continue
            kept.add(spot.full)
            async with self._lock(spot.full):
                file = self._watched.get(spot.full)
                is_new = file is None or page not in file.pages
                asked = _Page(place, path, spot.root)
                if file is None:
                    file = self._watched[spot.full] = _Watched(spot, kind_of(path, spot.path) in ("env", "secret"))
                    file.pages[page] = asked
                    await self._begin(file)
                file.pages[page] = asked
                if is_new and version != file.version:
                    await self._catch_up(file, page, version)
        for full, file in self._watched.items():
            if full not in kept:
                file.pages.pop(page, None)
        self._let_go()

    async def _begin(self, file: _Watched) -> None:
        file.git_dir = await _git_dir_of(file.spot)
        file.branch = _branch(file.git_dir) if file.git_dir else None
        # First we listen and then we read, so nothing is missed in between.
        self._listen()
        try:
            found = await asyncio.to_thread(disk.read, file.spot, _MOST_TO_LOOK_AT)
        except Refused:
            return
        file.version, file.stamp = self._version(file, found), found.stamp

    async def _catch_up(self, file: _Watched, page: str, version: str | None) -> None:
        """Somebody was quicker than the page, between opening and listening."""
        if file.version is None:
            return await self._tell(file, {"type": "gone", "to": None}, only=page)
        old, new = (self._versions.get(file.spot.full, one) for one in (version, file.version))
        pieces = None
        if old and new and old.branch == new.branch:
            pieces = changes(old.text.split("\n"), new.text.split("\n"))
        event = {
            "type": "changed",
            "from": version,
            "version": file.version,
            "changes": pieces,
            "by": "else",
            "who": None,
        }
        await self._tell(file, event, only=page, text=new.text if new else None)

    def _version(self, file: _Watched, found: disk.Found) -> str:
        """The text is kept, so that the next change can be told as one."""
        if found.data is None or file.is_secret:
            return version_of(found.data if found.data is not None else repr(found.stamp).encode())
        version = version_of(found.data)
        if self._versions.get(file.spot.full, version) is None:
            try:
                self._versions.keep(file.spot.full, version, texts.read(found.data)[0], file.branch)
            except texts.NotText:
                pass
        return version

    def _listen(self) -> None:
        heads = {os.path.join(file.git_dir, "HEAD") for file in self._watched.values() if file.git_dir}
        self._watcher.set(self._watched.keys() | heads)

    def _let_go(self) -> None:
        for full in [full for full, file in self._watched.items() if not file.pages]:
            if timer := self._watched.pop(full).timer:
                timer.cancel()
        self._listen()

    def _heard(self, name: str) -> None:
        loop = asyncio.get_running_loop()
        file = self._watched.get(name)
        if file is None:
            git_dir = os.path.dirname(name)
            if git_dir not in self._branch_timers:
                self._branch_timers[git_dir] = loop.call_later(_QUIET, self._go, self._look_at_branch(git_dir))
            return
        # Now, because a run can be over by the time it is told.
        file.runs |= self._runs_in(name)
        file.since = file.since or loop.time()
        self._look_later(file, min(_QUIET, max(0.0, file.since + _AT_THE_LATEST - loop.time())))

    def _look_later(self, file: _Watched, wait: float) -> None:
        if file.timer:
            file.timer.cancel()
        file.timer = asyncio.get_running_loop().call_later(wait, self._look_now, file)

    def _look_now(self, file: _Watched) -> None:
        file.timer = file.since = None
        self._go(self._look(file))

    def _go(self, work: Any) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _look(self, file: _Watched) -> None:
        full = file.spot.full
        async with self._lock(full):
            if self._watched.get(full) is not file:
                return
            try:
                found = await asyncio.to_thread(disk.read, file.spot, _MOST_TO_LOOK_AT)
            except Refused:
                return await self._look_for_it(file)
            file.is_missing, file.went_to = False, None
            if found.stamp == file.stamp:
                return
            version = self._version(file, found)
            runs, file.runs = file.runs, set()
            if version == file.version:
                file.stamp = found.stamp
                return
            new = self._versions.get(full, version)
            await self._tell_changed(file, version, found.stamp, new.text if new else None, *await self._by(runs))

    async def _look_for_it(self, file: _Watched) -> None:
        if not file.is_missing:
            file.is_missing, file.went_to = True, self._watcher.where(file.spot.full)
            self._look_later(file, _COMES_BACK)
        elif file.version is not None:
            file.version = file.stamp = None
            await self._tell(file, {"type": "gone", "to": file.went_to})

    async def _look_at_branch(self, git_dir: str) -> None:
        self._branch_timers.pop(git_dir, None)
        await _until_git_is_done(git_dir)
        branch = _branch(git_dir)
        for file in list(self._watched.values()):
            if file.git_dir == git_dir and file.branch != branch:
                file.branch = branch
                await self._tell(file, {"type": "branch", "branch": branch or None})

    async def _tell_changed(
        self, file: _Watched, version: str, stamp: disk.Stamp | None, text: str | None, by: By, who: str | None
    ) -> None:
        old = self._versions.get(file.spot.full, file.version)
        if file.git_dir:
            await _until_git_is_done(file.git_dir)
            branch = _branch(file.git_dir)
            if branch != file.branch:
                file.branch = branch
                await self._tell(file, {"type": "branch", "branch": branch or None})
        before, file.version, file.stamp = file.version, version, stamp or file.stamp
        if before == version:
            return
        pieces = None
        # What was given out on another branch is not brought together by itself. The page asks for all of it.
        if old is not None and text is not None and old.branch == file.branch:
            pieces = changes(old.text.split("\n"), text.split("\n"))
        event = {
            "type": "changed",
            "from": before,
            "version": version,
            "changes": pieces,
            "by": by,
            "who": who,
        }
        await self._tell(file, event, text=None if file.is_secret else text)

    async def _tell(
        self, file: _Watched, event: dict[str, Any], *, only: str | None = None, text: str | None = None
    ) -> None:
        told: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        for name, page in list(file.pages.items()):
            if only is not None and name != only:
                continue
            mine = {"type": event["type"], **page.place.told, "path": page.path, **event}
            if event["type"] == "changed":
                key = tuple(page.place.told.values())
                if key not in told:
                    told[key] = await self._marks(page.place, file.spot, text)
                mine["marks"] = told[key]
            if to := event.get("to"):
                mine["to"] = os.path.relpath(to, page.root) if to.startswith(page.root + "/") else None
            await self._out.broadcast(name, mine)

    # Who, and against what

    def _lock(self, full: str) -> asyncio.Lock:
        lock = self._locks.get(full)
        if lock is None:
            lock = self._locks[full] = asyncio.Lock()
        return lock

    def _runs_in(self, full: str) -> set[str]:
        """The sessions with a run under way in the folder of this file."""
        return {
            id
            for id, record in self._keeper.records.items()
            if self._agent.is_running(id) and full.startswith(os.path.realpath(record.root or record.folder) + "/")
        }

    async def _by(self, runs: set[str]) -> tuple[By, str | None]:
        """When several work in the same folder, nobody can say which of them it was."""
        if not runs:
            return "else", None
        found = [await self._agent.db.get_session(id) for id in runs]
        names = {AGENT_NAMES.get(session.agent_id) for session in found if session}
        return "agent", names.pop() if len(names) == 1 else None

    def began_at(self, place: Place) -> str:
        """The commit that the session began with, or the last one. Before the first one there is none, and then
        Git takes this for a tree without files."""
        record = self._keeper.records.get(place.session.id) if place.session else None
        if record is None or not record.root or record.start is None:
            return "HEAD"
        return record.start or _NOTHING

    async def _marks(self, place: Place, spot: Spot, now: str | None) -> list[dict[str, Any]]:
        if now is None:
            return []
        start, folder = self.began_at(place), os.path.dirname(spot.full)
        code, before, _ = await run(["git", "show", f"{start}:./{spot.name}"], folder)
        if len(before) > _MOST_TO_CHANGE or "\ufffd" in before or "\0" in before:
            return []
        # When it was not there, all of it is new. But not when Git has nothing to do with it.
        if code != 0 and (await run(["git", "check-ignore", "-q", "--", spot.name], folder))[0] != 1:
            return []
        return marks(texts.as_sent(before if code == 0 else "").split("\n"), now.split("\n"))


def _bring_in(spot: Spot, mine: str, common: str | None, based_on: str | None) -> _Saved:
    found = disk.read(spot, _MOST_TO_CHANGE)
    if found.data is None:
        raise Refused(413, words.FILE_TOO_LARGE)
    if not found.can_write:
        raise Refused(403, words.FILE_NOT_ALLOWED)
    version = version_of(found.data)
    try:
        theirs, shape = texts.read(found.data)
    except texts.NotText as exc:
        raise Refused(400, words.NOT_A_TEXT) from exc
    if common is None:
        if version != based_on:
            return _Saved("base_needed")
        common = theirs
    merged = merge(common.split("\n"), mine.split("\n"), theirs.split("\n"))
    if merged.clashes:
        return _Saved("clash", version, theirs, places=[clash.told() for clash in merged.clashes])
    text = "\n".join(merged.lines)
    stamp = found.stamp
    if text != theirs:
        data = _in_bytes(text, shape, theirs)
        stamp = disk.replace(spot, data, found)
        version = version_of(data)
    return _Saved("done", version, text, theirs, theirs != common, stamp=stamp)


def _in_bytes(text: str, shape: texts.Shape, before: str) -> bytes:
    """Only bytes that say the same as the text when they are read again."""
    try:
        data = texts.write(text, shape, before)
        if texts.read(data)[0] != text:
            raise Refused(400, words.NOT_A_TEXT)
    except (UnicodeError, texts.NotText) as exc:
        raise Refused(400, words.NOT_A_TEXT) from exc
    if len(data) > _MOST_TO_CHANGE:
        raise Refused(413, words.FILE_TOO_LARGE)
    return data


async def _git_dir_of(spot: Spot) -> str | None:
    return await ask(os.path.dirname(spot.full), "rev-parse", "--absolute-git-dir")


def _branch(git_dir: str) -> str:
    """Read from the files of Git, because every save asks for it. While its commits are put on top of others
    it still counts as the branch that it was, although Git is on none then."""
    for name in ("rebase-merge/head-name", "rebase-apply/head-name", "HEAD"):
        try:
            said = Path(git_dir, name).read_text().strip()
        except (OSError, UnicodeError):
            continue
        if "refs/heads/" in said:
            return said.split("refs/heads/", 1)[1]
    return ""


async def _until_git_is_done(git_dir: str) -> None:
    """On the way to another branch Git changes the files first, and says at the end where it is."""
    lock = Path(git_dir, "index.lock")
    for _ in range(40):
        try:
            if time.time() - lock.stat().st_mtime > 10:
                # Left behind by a crash.
                return
        except OSError:
            return
        await asyncio.sleep(0.05)


async def _known_to_git(spot: Spot, git_dir: str | None) -> tuple[bool, bool]:
    if git_dir is None:
        return False, False
    folder = os.path.dirname(spot.full)
    listed, ignored = await asyncio.gather(
        ask(folder, "--literal-pathspecs", "ls-files", "-z", "--", spot.name),
        ask(folder, "check-ignore", "-q", "--", spot.name),
    )
    return bool(listed), ignored is not None


__all__ = ["Files", "Place", "kind_of", "true_folder", "version_of"]
