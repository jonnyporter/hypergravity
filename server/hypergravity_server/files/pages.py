"""Files that a person has open: reads them, saves next to others who write, and tells every page what changed."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Literal
from weakref import WeakValueDictionary

from .. import git_work, words
from ..agent import AgentRunner, SessionBroadcaster
from ..agents.catalog import AGENT_NAMES
from ..git_run import run
from ..models import SessionSummary
from ..work_keeper import WorkKeeper
from . import disk
from . import text as texts
from .branch import Branch, branch_of, git_dir_of, known_to_git, until_git_is_done
from .hiding import looks_like_env, looks_secret
from .merge import changes, marks
from .saving import MOST_TO_CHANGE, Versions, bring_in, in_bytes, version_of
from .spots import Refused, Spot, find, true_folder
from .typed import ByHand, Dropped
from .watching import Watcher

Kind = Literal["text", "env", "secret", "picture", "binary", "large"]
By = Literal["agent", "person", "else"]

_MOST_TO_LOOK_AT = 5 * 1024 * 1024
_MOST_WATCHED = 100
_MOST_DELETED = 20
# So many files of a run are searched for lines that were moved.
_MOST_TOUCHED = 300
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
    if any(looks_like_env(name) for name in names):
        return "env"
    if any(looks_secret(name) for name in names):
        return "secret"
    return "picture" if os.path.splitext(names[-1])[1].lower() in _PICTURES else "text"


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
    branch: Branch | None = None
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
class _Deleted:
    place: Place
    spot: Spot
    # Still open, so its content is there whatever happens in the Trash. For a link: what it led to.
    file: int | None
    is_folder: bool = False
    led_to: str | None = None
    version: str = ""
    inside: list[str] = field(default_factory=list)


class Files:
    def __init__(self, agent: AgentRunner, keeper: WorkKeeper) -> None:
        self._agent, self._keeper = agent, keeper
        self._versions = Versions()
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._out = SessionBroadcaster()
        self._watched: dict[str, _Watched] = {}
        self._watcher = Watcher(self._heard)
        self._branch_timers: dict[str, asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._deleted: OrderedDict[str, _Deleted] = OrderedDict()
        self._by_hand = ByHand(agent.db)
        # Runs that have just ended, and whose files are looked at.
        self._ending: set[asyncio.Task[None]] = set()
        # When each file was opened the last time, for each folder.
        self.opened: dict[str, dict[str, float]] = {}

    async def start(self) -> None:
        await self._by_hand.start()
        self._keeper.files = self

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
        await self._by_hand.close()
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
            asyncio.to_thread(disk.read, spot, 0 if kind == "picture" else _MOST_TO_LOOK_AT),
            git_dir_of(os.path.dirname(spot.full)),
        )
        branch = branch_of(git_dir) if git_dir else None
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
            if why_not is None and found.size > MOST_TO_CHANGE:
                why_not = "large"
        if why_not is None and not found.can_write:
            why_not = "read_only"
        version = _version_of(found, is_secret=is_secret)
        if text is not None and why_not is None and not is_secret:
            self._versions.keep(spot.full, version, text, branch)
        self.opened.setdefault(spot.root, {})[spot.path] = time.time()
        (is_in_git, is_ignored), told = await asyncio.gather(
            known_to_git(os.path.dirname(spot.full), spot.name, git_dir),
            self._marks(place, spot, None if is_secret else text),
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
            "branch": branch.name or None if branch else None,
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
        return await self._save(place, spot, sent, based_on, base, is_secret=is_secret)

    async def _save(
        self, place: Place, spot: Spot, sent: str, based_on: str | None, base: str | None, *, is_secret: bool = False
    ) -> dict[str, Any]:
        mine = texts.as_sent(sent)
        async with self.lock(spot.full):
            git_dir = await git_dir_of(os.path.dirname(spot.full))
            given = self._versions.get(spot.full, based_on)
            common = texts.as_sent(base) if base is not None else given.text if given else None
            for _ in range(_TRIES):
                branch = None
                if git_dir:
                    await until_git_is_done(git_dir)
                    branch = branch_of(git_dir)
                    if given is not None and given.branch != branch:
                        return {"state": "other_branch", "branch": branch.name or None}
                runs = self._runs_in(spot.full)
                try:
                    saved = await asyncio.to_thread(bring_in, spot, mine, common, based_on, is_secret=is_secret)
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
            who = (await self._by(runs))[1] if saved.was_changed else None
            if file := self._watched.get(spot.full):
                await self._tell_changed(file, saved.version, saved.stamp, saved.text, "person", None)
            if not is_secret and not place.is_alone:
                # What others have done since the last look counts first.
                await self._compare(spot.full, saved.theirs, branch, who, runs)
                again = self._by_hand.typed(spot.full, saved.theirs, saved.text, branch.first if branch else None)
                await self._tell_dropped(spot.full, None, again, runs)
            if saved.version != saved.before:
                await self._tell_session(place, [(spot.path, saved.before, saved.version)], [spot.path])
        answer = {"state": "saved", "version": saved.version, "marks": told}
        if pieces := changes(sent.split("\n"), saved.text.split("\n")):
            answer |= {"state": "merged", "changes": pieces, "who": who}
        return answer

    async def new(self, place: Place, path: str, text: str, *, is_folder: bool) -> dict[str, Any]:
        def make() -> Spot:
            spot = disk.room_for(place.folder, path)
            if is_folder:
                disk.make_folder(spot)
                return spot
            data = in_bytes(texts.as_sent(text), texts.Shape(), "")
            disk.make(spot, data, is_private=kind_of(spot.path) in ("env", "secret"))
            return spot

        spot = await asyncio.to_thread(make)
        if not is_folder:
            await self._tell_session(place, [(spot.path, None, _what_is_there(spot)[0])], [spot.path])
        if text and not is_folder and kind_of(spot.path) not in ("env", "secret"):
            git_dir = await git_dir_of(os.path.dirname(spot.full))
            branch = branch_of(git_dir).first if git_dir else None
            self._by_hand.typed(spot.full, "", texts.as_sent(text), branch)
        return {"path": spot.path}

    async def rename(self, place: Place, path: str, to: str) -> dict[str, Any]:
        def move() -> tuple[Spot, Spot, str, list[str]]:
            spot = find(place.folder, path, follows=False)
            if not spot.path or not os.path.lexists(spot.full):
                raise Refused(404, words.NO_SUCH_FILE)
            other = disk.room_for(place.folder, to)
            if other.full.startswith(spot.full + "/"):
                raise Refused(400, words.NAME_DOES_NOT_WORK)
            version, inside = _what_is_there(spot)
            disk.move(spot, other)
            return spot, other, version, inside

        before, now, version, inside = await asyncio.to_thread(move)
        self._by_hand.moved(before.full, now.full)
        await self._tell_session(
            place, [(before.path, version, None), (now.path, None, version)],
            [*inside, *(now.path + path.removeprefix(before.path) for path in inside)],
        )  # fmt: skip
        return {"path": now.path}

    async def delete(self, place: Place, path: str) -> dict[str, Any]:
        """Into the Trash. Whoever takes it back gets it from here, also when the Trash was emptied since."""

        def take() -> _Deleted:
            spot = find(place.folder, path, follows=False)
            if not spot.path or not os.path.lexists(spot.full):
                raise Refused(404, words.NO_SUCH_FILE)
            version, inside = _what_is_there(spot)
            if os.path.islink(spot.full):
                return _Deleted(place, spot, None, led_to=os.readlink(spot.full), version=version, inside=inside)
            is_folder = os.path.isdir(spot.full)
            how = os.O_EVTONLY if is_folder else os.O_RDONLY
            try:
                file = os.open(spot.full, how | os.O_NONBLOCK | os.O_NOFOLLOW)
                return _Deleted(place, spot, file, is_folder, version=version, inside=inside)
            except OSError as exc:
                raise Refused(403, words.FILE_NOT_ALLOWED) from exc

        taken = await asyncio.to_thread(take)
        if not await git_work.to_trash(taken.spot.full):
            self._forget(taken)
            raise Refused(403, words.FILE_NOT_ALLOWED)
        self._by_hand.forget(taken.spot.full)
        await self._tell_session(place, [(taken.spot.path, taken.version, None)], taken.inside)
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
        await self._tell_session(taken.place, [(taken.spot.path, None, taken.version)], taken.inside)
        return {"path": taken.spot.path}

    async def was_written(
        self, place: Place, spot: Spot, before: str | None, now: str, stamp: disk.Stamp, *, is_here: bool
    ) -> None:
        """Somebody has changed names or values. In the copies it went to along with that nobody has worked."""
        if file := self._watched.get(spot.full):
            await self._tell_changed(file, now, stamp, None, "person", None)
        if is_here:
            await self._tell_session(place, [(spot.path, before, now)], [spot.path])

    async def _tell_session(
        self, place: Place, changes: list[tuple[str, str | None, str | None]], files: list[str]
    ) -> None:
        """What a person does on a page of a session belongs to its work. The agent hears it with the next message."""
        if place.session is not None:
            await self._keeper.changed_by_hand(place.session, changes, files)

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
        self._drop_unwatched()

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
            async with self.lock(spot.full):
                file = self._watched.get(spot.full)
                is_new = file is None or page not in file.pages
                asked = _Page(place, path, spot.root)
                if file is None:
                    file = self._watched[spot.full] = _Watched(spot, kind_of(path, spot.path) in ("env", "secret"))
                    file.pages[page] = asked
                    await self._begin(file)
                file.pages[page] = asked
                # An app says from time to time what it has. One that has no version learns of the next change.
                if version != file.version and (is_new or version is not None):
                    await self._catch_up(file, page, version)
        for full, file in self._watched.items():
            if full not in kept:
                file.pages.pop(page, None)
        self._drop_unwatched()

    async def _begin(self, file: _Watched) -> None:
        file.git_dir = await git_dir_of(os.path.dirname(file.spot.full))
        file.branch = branch_of(file.git_dir) if file.git_dir else None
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
        version = _version_of(found, is_secret=file.is_secret)
        if found.data is None or file.is_secret:
            return version
        if self._versions.get(file.spot.full, version) is None:
            try:
                self._versions.keep(file.spot.full, version, texts.read(found.data)[0], file.branch)
            except texts.NotText:
                pass
        return version

    def _listen(self) -> None:
        heads = {os.path.join(file.git_dir, "HEAD") for file in self._watched.values() if file.git_dir}
        self._watcher.set(self._watched.keys() | heads)

    def _drop_unwatched(self) -> None:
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
        async with self.lock(full):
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
            by, who = await self._by(runs)
            await self._tell_changed(file, version, found.stamp, new.text if new else None, by, who)
            if new is not None and not file.is_secret:
                await self._compare(full, new.text, file.branch, who, runs)

    async def _look_for_it(self, file: _Watched) -> None:
        if not file.is_missing:
            file.is_missing, file.went_to = True, self._watcher.where(file.spot.full)
            self._look_later(file, _COMES_BACK)
        elif file.version is not None:
            file.version = file.stamp = None
            await self._tell(file, {"type": "gone", "to": file.went_to})

    async def _look_at_branch(self, git_dir: str) -> None:
        self._branch_timers.pop(git_dir, None)
        await until_git_is_done(git_dir)
        branch = branch_of(git_dir)
        for file in list(self._watched.values()):
            if file.git_dir == git_dir:
                before, file.branch = file.branch, branch
                if before != branch:
                    await self._tell(file, {"type": "branch", "branch": branch.name or None})

    async def _tell_changed(
        self, file: _Watched, version: str, stamp: disk.Stamp | None, text: str | None, by: By, who: str | None
    ) -> None:
        old = self._versions.get(file.spot.full, file.version)
        if file.git_dir:
            await until_git_is_done(file.git_dir)
            last, file.branch = file.branch, branch_of(file.git_dir)
            if last != file.branch:
                await self._tell(file, {"type": "branch", "branch": file.branch.name or None})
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

    # Lines that a person typed and somebody else took out

    async def dropped(self, place: Place) -> dict[str, Any]:
        if self._ending:
            await asyncio.wait(self._ending, timeout=15)
        root = true_folder(place.folder)
        return {
            "dropped": [
                {"id": one.id, "path": os.path.relpath(full, root), "lines": one.lines, "who": one.who, "at": one.at}
                for full, one in self._by_hand.dropped_in(root)
            ]
        }

    async def bring_back(self, place: Place, id: str) -> dict[str, Any]:
        spot, one = self._dropped_there(place, id)
        if not os.path.lexists(spot.full):
            # All of it is gone, so all of it comes back.
            await self.new(place, spot.path, one.mine, is_folder=False)
            await self._let_go(spot.full, id)
            opened = await self.open(place, spot.path)
            return {"state": "saved", "version": opened["version"], "marks": opened["marks"]}
        git_dir = await git_dir_of(os.path.dirname(spot.full))
        branch = branch_of(git_dir) if git_dir else None
        if self._by_hand.branch_of(spot.full) != (branch.first if branch else None):
            return {"state": "other_branch", "branch": branch.name or None if branch else None}
        saved = await self._save(place, spot, one.mine, None, one.without)
        if saved["state"] == "clash":
            return {**saved, "mine": one.mine}
        await self._let_go(spot.full, id)
        return {"state": "saved", "version": saved["version"], "marks": saved["marks"]}

    async def let_go(self, place: Place, id: str) -> None:
        spot, _ = self._dropped_there(place, id)
        await self._let_go(spot.full, id)

    async def _let_go(self, full: str, id: str) -> None:
        if self._by_hand.let_go(full, id):
            await self._tell_dropped(full, None, [id], self._runs_in(full))

    def _dropped_there(self, place: Place, id: str) -> tuple[Spot, Dropped]:
        root = true_folder(place.folder)
        for full, one in self._by_hand.dropped_in(root):
            if one.id == id:
                return Spot(root, os.path.relpath(full, root)), one
        raise Refused(404, words.CANNOT_UNDO)

    async def _compare(
        self, full: str, now: str | None, branch: Branch | None, who: str | None, runs: set[str]
    ) -> None:
        dropped, again = await self._by_hand.changed(full, now, branch.first if branch else None, who)
        await self._tell_dropped(full, dropped, again, runs)

    async def _tell_dropped(self, full: str, dropped: Dropped | None, again: list[str], runs: set[str]) -> None:
        """To everybody who has the file open, and to the sessions in which it happened. Without lines: they are
        there again."""
        events: list[dict[str, Any]] = [{"type": "dropped", "id": id, "lines": [], "who": None} for id in again]
        if dropped is not None:
            events.append({"type": "dropped", "id": dropped.id, "lines": dropped.lines, "who": dropped.who})
        for event in events:
            if file := self._watched.get(full):
                await self._tell(file, event)
            for id in runs:
                if folder := self._folder_of(id):
                    path = os.path.relpath(full, folder)
                    await self._agent.broadcaster.broadcast(id, {**event, "session": id, "path": path})

    async def run_begins(self, session_id: str) -> None:
        """What has changed until now was not the agent."""
        if folder := self._folder_of(session_id):
            await self._look_at_typed(folder, None, set())

    def run_ended(self, session_id: str) -> None:
        """Files that nobody has open are only looked at now."""
        task = asyncio.create_task(self._after_run(session_id))
        for tasks in (self._tasks, self._ending):
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def _after_run(self, session_id: str) -> None:
        if commands := self._keeper.live(session_id).commands:
            await asyncio.wait(commands, timeout=10)
        folder = self._folder_of(session_id)
        if folder is None or not self._by_hand.files_in(folder):
            return
        _, who = await self._by({session_id, *self._runs_in(os.path.join(folder, "any"))})
        await self._look_at_typed(folder, who, {session_id})
        open_ones, record = self._by_hand.dropped_in(folder), self._keeper.records.get(session_id)
        if not open_ones or record is None or record.root is None:
            return
        # Moved into another file is not dropped.
        for path in record.touched[-_MOST_TOUCHED:]:
            other = os.path.join(record.root, path)
            if kind_of(path) != "text" or (now := await self._text_of(other)) is None:
                continue
            lines = now.split("\n")
            for full, one in open_ones:
                if full != other and one.is_in(lines, elsewhere=True):
                    await self._let_go(full, one.id)

    async def _look_at_typed(self, folder: str, who: str | None, runs: set[str]) -> None:
        for full in self._by_hand.files_in(folder):
            async with self.lock(full):
                git_dir = await git_dir_of(os.path.dirname(full))
                if git_dir:
                    await until_git_is_done(git_dir)
                now = await self._text_of(full)
                if now is not None or not os.path.lexists(full):
                    await self._compare(full, now, branch_of(git_dir) if git_dir else None, who, runs)

    async def _text_of(self, full: str) -> str | None:
        """Nothing when it is not there, or no text any more."""

        def read() -> str | None:
            try:
                found = disk.read(Spot(os.path.dirname(full), os.path.basename(full)), MOST_TO_CHANGE)
                return texts.read(found.data)[0] if found.data is not None else None
            except (Refused, texts.NotText):
                return None

        return await asyncio.to_thread(read)

    def _folder_of(self, session_id: str) -> str | None:
        record = self._keeper.records.get(session_id)
        try:
            return true_folder(record.folder) if record is not None else None
        except Refused:
            return None  # Somebody has taken it away.

    def forget(self, folder: str) -> None:
        """A copy that was taken away, with all that was typed in it."""
        self._by_hand.forget(os.path.realpath(folder))

    # Who, and against what

    def lock(self, full: str) -> asyncio.Lock:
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
        if len(before) > MOST_TO_CHANGE or "\ufffd" in before or "\0" in before:
            return []
        # When it was not there, all of it is new. But not when Git has nothing to do with it.
        if code != 0 and (await run(["git", "check-ignore", "-q", "--", spot.name], folder))[0] != 1:
            return []
        return marks(texts.as_sent(before if code == 0 else "").split("\n"), now.split("\n"))


__all__ = ["Files", "Place", "kind_of", "true_folder", "version_of"]


def _version_of(found: disk.Found, *, is_secret: bool) -> str:
    return version_of(found.data if found.data is not None else repr(found.stamp).encode(), is_secret=is_secret)


def _what_is_there(spot: Spot) -> tuple[str, list[str]]:
    """Its version, and what of it counts as a file that was changed when it goes away."""
    if os.path.isdir(spot.full) and not os.path.islink(spot.full):
        inside: list[str] = []
        for folder, folders, names in os.walk(spot.full):
            folders[:] = [name for name in folders if name.lower() != ".git"]
            inside += [os.path.relpath(os.path.join(folder, name), spot.root) for name in names]
            if len(inside) >= _MOST_TOUCHED:
                break
        return "folder", inside[:_MOST_TOUCHED]
    try:
        version = _version_of(disk.read(spot, MOST_TO_CHANGE), is_secret=kind_of(spot.path) in ("env", "secret"))
    except Refused:
        version = "unknown"
    return version, [spot.path]
