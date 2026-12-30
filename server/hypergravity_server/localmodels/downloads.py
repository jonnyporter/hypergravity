"""Fetches models from huggingface.co, one after the other.

A file has the ending .part until it is whole and its sum is right, so nothing takes half a model
for a whole one. What was fetched stays when the internet goes, the helper ends or the Mac starts
again, and the download goes on from there.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import logging
import os
import shutil
import sys
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, NamedTuple

import httpx

from ..config import _write_private_file
from ..night_power import KeepAwakeGuard
from . import drives, fit, words
from .find import drive_of, file_size, read_json
from .finish import finish
from .hub import Hub, HubError, Offer, RemoteFile, Variant, refused
from .mac import free_on_disk, is_beside

logger = logging.getLogger(__name__)

_FILE = "downloads.json"
_PART = ".part"
_PIECE = 1024 * 1024
# Seconds that a drive may take to write one piece, and all that macOS still holds back for it.
_WRITING, _WRITING_ALL = 120.0, 900.0
_TELL_EVERY = 0.5
# The speed is that of the last seconds.
_SPEED_OVER = 8.0
_FIRST_PAUSE = 1.0
_LONGEST_PAUSE = 60.0
# So much stays free: macOS needs room to work, other drives only a little.
KEEP_FREE = 10 * 10**9
KEEP_FREE_ELSEWHERE = 10**9
# To check a part that is this large takes long enough to say so.
_SLOW_TO_CHECK = 2 * 10**9

WAITING, RUNNING, PAUSED, OFFLINE = "waiting", "running", "paused", "offline"
CHECKING, DONE, FAILED, CANCELLED = "checking", "done", "failed", "cancelled"
ACTIVE = (WAITING, RUNNING, OFFLINE, CHECKING)

Tell = Callable[[dict[str, Any]], Awaitable[None]]


class NoRoom(Exception):
    """`str()` is what a person reads."""


class Wanted(NamedTuple):
    """One file to fetch, and where it goes."""

    repo: str
    revision: str
    path: str
    size: int
    sum: str
    place: str


class _Damaged(Exception):
    pass


class _Taken(Exception):
    """A file has appeared where this one was to go."""


@dataclass
class Download:
    id: str
    repo: str
    variant: str
    title: str
    folder: str
    files: list[Wanted]
    family: str = ""
    params: str = ""
    quant: str = ""
    state: str = WAITING
    why: str = ""
    # The model it became.
    model_id: str = ""
    # It is only the helper of a model that is here already, and this is the model.
    helper_of: str = ""
    # What was written here. Cancelling removes only this.
    written: list[str] = field(default_factory=list)
    # What was there before, and has the right content.
    checked: list[str] = field(default_factory=list)
    done: int = 0
    seen: deque[tuple[float, int]] = field(default_factory=lambda: deque(maxlen=64))

    @property
    def total(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def speed(self) -> float:
        """Bytes in a second, over the last few."""
        if self.state != RUNNING or len(self.seen) < 2:
            return 0.0
        (begun, before), (at, now) = self.seen[0], self.seen[-1]
        return max(0, now - before) / (at - begun) if at - begun > 0.4 else 0.0

    def count(self, done: int) -> None:
        self.done = done
        now = time.monotonic()
        while self.seen and self.seen[0][0] < now - _SPEED_OVER:
            self.seen.popleft()
        self.seen.append((now, done))

    def row(self) -> dict[str, Any]:
        speed, total = self.speed, self.total
        left = (total - self.done) / speed if speed else None
        return {
            "id": self.id, "repo": self.repo, "variant": self.variant, "display_name": self.title,
            "state": self.state, "line": self.line, "done_bytes": self.done, "total_bytes": total,
            "progress": min(1.0, self.done / total) if total else 0.0,
            "bytes_per_second": round(speed) if speed else None,
            "seconds_left": None if left is None else round(left),
            "left_line": None if left is None else words.time_left(left),
            "folder": self.folder, "model_id": self.model_id or None, "why": self.why or None,
            "helper_of": self.helper_of or None,
        }

    @property
    def line(self) -> str:
        return {
            WAITING: words.DOWNLOAD_WAITING, PAUSED: words.DOWNLOAD_PAUSED,
            OFFLINE: words.DOWNLOAD_OFFLINE, CHECKING: words.DOWNLOAD_CHECKING,
            DONE: words.DOWNLOAD_DONE, FAILED: words.download_failed(self.why),
            CANCELLED: words.DOWNLOAD_CANCELLED,
        }.get(self.state) or words.downloading(self.done, self.total)

    def as_dict(self) -> dict[str, Any]:
        names = ("id", "repo", "variant", "title", "folder", "family", "params", "quant", "state",
                 "why", "helper_of", "written", "checked")
        return {name: getattr(self, name) for name in names} | {"files": [list(f) for f in self.files]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Download:
        files = [Wanted(*file) for file in data.pop("files")]
        if not files or not all(isinstance(f.size, int) for f in files):
            raise ValueError("no files")
        return cls(files=files, **data)


class Downloads:
    def __init__(self, hub: Hub, folder: Path) -> None:
        self.hub = hub
        self._file = folder / _FILE
        self.all: list[Download] = []
        # Who hears about every change, and who gives the name of the model that has arrived.
        self.tell: Tell | None = None
        self.arrived: Callable[[Download], Awaitable[str]] | None = None
        # Which files the other models on this Mac need.
        self.needed: Callable[[Download], set[str]] = lambda _: set()
        self._now: Download | None = None
        self._task: asyncio.Task[None] | None = None
        self._told = 0.0

    # --- From the start of the helper to its end ---

    async def start(self) -> None:
        """Goes on with what was going on when the helper ended."""
        listed = (await asyncio.to_thread(read_json, self._file)).get("downloads")
        for item in listed if isinstance(listed, list) else []:
            try:
                download = Download.from_dict(dict(item))
            except (TypeError, ValueError, KeyError):
                continue
            if download.state in ACTIVE:
                download.state = WAITING
            with suppress(drives.DriveSilent):
                download.done = await _ask(download, _there, download)
            self.all.append(download)
        self._next()

    async def close(self) -> None:
        # What is going on stays written down as it is, so that it goes on next time.
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _save(self) -> None:
        kept = [d.as_dict() for d in self.all if d.state != DONE]
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            _write_private_file(self._file, json.dumps({"downloads": kept}) + "\n")
        except OSError as exc:
            logger.warning("The list of downloads could not be written: %s", exc)

    # --- What a person does ---

    def get(self, id: str) -> Download | None:
        return next((d for d in self.all if d.id == id), None)

    def of(self, repo: str, variant: str) -> Download | None:
        """The one for this model that is not over yet."""
        return next(
            (d for d in self.all if d.repo == repo and d.variant == variant and d.state != DONE), None
        )

    def rows(self) -> list[dict[str, Any]]:
        return [d.row() for d in self.all]

    async def add(
        self, offer: Offer, variant: Variant, folder: Path, *, helper: Variant | None = None,
        helper_of: str = "",
    ) -> Download:
        """`folder` is the one for models. The person's models are never written over. `helper` is
        fetched along with the model."""
        if there := self.of(variant.repo, variant.name):
            if there.state in (PAUSED, FAILED):
                await self.resume(there)
            return there
        variant = await self.hub.with_files(variant)
        files: list[Wanted] = []
        if helper is not None and helper.repo == variant.repo:
            variant, helper = replace(variant, files=[*variant.files, *helper.files]), None
        for one in (variant, helper):
            if one is not None:
                place = await asyncio.to_thread(drives.ask, folder, _place_for, one, folder)
                files += [_wanted(one, file, place) for file in one.files]
        download = Download(
            id=uuid.uuid4().hex[:12], repo=variant.repo, variant=variant.name, title=offer.title,
            folder=str(Path(files[0].place).parent), family=variant.found.family,
            params=variant.found.params, quant=variant.found.quant, helper_of=helper_of,
            # The small ones first. They say what the model is.
            files=sorted(files, key=lambda f: f.size),
        )
        return await self.begin(download)

    async def begin(self, download: Download) -> Download:
        """Fetches exactly these files."""
        download.done = await _ask(download, _there, download)
        await _ask(download, _check_room, download)
        # Two calls at once may have come this far.
        if there := self.of(download.repo, download.variant):
            return there
        self.all = [d for d in self.all if (d.repo, d.variant) != (download.repo, download.variant)]
        self.all.append(download)
        self._next()
        await self._changed(download)
        return download

    async def pause(self, download: Download) -> None:
        if download.state in ACTIVE:
            download.state = PAUSED
            await finish(self._end(download))

    async def resume(self, download: Download) -> None:
        if download.state in (PAUSED, FAILED):
            download.done = await _ask(download, _there, download)
            await _ask(download, _check_room, download)
            download.state, download.why = WAITING, ""
            self._next()
            await self._changed(download)

    async def cancel(self, download: Download) -> None:
        """Removes what was fetched, and nothing else."""
        if download in self.all:
            self.all.remove(download)
        was_done, download.state = download.state == DONE, CANCELLED
        try:
            await finish(self._end(download, remove=not was_done))
        except drives.DriveSilent:
            # What was fetched is still there, so it stays in the list and can be removed later.
            download.state, download.why = FAILED, words.WHY_DRIVE_SILENT
            self.all.append(download)
            await self._changed(download)
            raise

    async def _end(self, download: Download, *, remove: bool = False) -> None:
        try:
            await self._stop(download)
            if remove:
                await _ask(download, self._remove, download)
            await self._changed(download)
        finally:
            self._next()

    def _remove(self, download: Download) -> None:
        needed = self._needed(download)
        for file in download.files:
            if os.path.realpath(file.place) in needed:
                continue
            Path(file.place + _PART).unlink(missing_ok=True)
            if file.place in download.written:
                Path(file.place).unlink(missing_ok=True)
        for folder in {Path(file.place).parent for file in download.files}:
            with suppress(OSError):
                for empty in (folder, folder.parent):
                    (empty / ".DS_Store").unlink(missing_ok=True)
                    empty.rmdir()

    def _needed(self, download: Download) -> set[str]:
        """What must stay where it is. Two sizes of a model share the part that sees, for example."""
        coming = {f.place for other in list(self.all) if other is not download for f in other.files}
        return {os.path.realpath(path) for path in coming | self.needed(download) if path}

    async def _stop(self, download: Download) -> None:
        if self._now is download and self._task is not None:
            task, self._task, self._now = self._task, None, None
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _changed(self, download: Download) -> None:
        self._save()
        await self._say(download)

    async def _say(self, download: Download) -> None:
        self._told = time.monotonic()
        if self.tell is not None:
            await self.tell(download.row())

    # --- Fetching ---

    def _next(self) -> None:
        if self._now is not None:
            return
        self._now = next((d for d in self.all if d.state == WAITING), None)
        if self._now is None:
            return
        self._now.state = RUNNING
        self._task = asyncio.create_task(self._run(self._now))
        self._task.add_done_callback(self._ended)

    def _ended(self, task: asyncio.Task[None]) -> None:
        if task.cancelled() or task is not self._task:
            return
        if problem := task.exception():
            logger.error("A download failed in a way nobody thought of", exc_info=problem)
            if self._now is not None:
                self._now.state, self._now.why = FAILED, words.WHY_OTHER
                self._save()
        self._now = self._task = None
        self._next()

    async def _run(self, download: Download) -> None:
        pause = _FIRST_PAUSE
        async with _AwakeMac():
            while True:
                before = download.done
                try:
                    await self._fetch(download)
                    break
                except _Taken:
                    continue
                except _Damaged:
                    why = words.WHY_DAMAGED
                except NoRoom:
                    why = words.WHY_NO_ROOM
                except HubError as exc:
                    if exc.is_offline:
                        why = ""
                    else:
                        why = {401: words.WHY_GATED, 403: words.WHY_GATED, 404: words.WHY_GONE,
                               410: words.WHY_GONE}.get(exc.status, words.WHY_OTHER)
                except httpx.HTTPError:
                    why = ""
                except OSError as exc:
                    why = await asyncio.to_thread(_reason, exc, download)
                if why:
                    download.state, download.why = FAILED, why
                    await self._changed(download)
                    return
                # No internet, or the site has trouble. It tries again by itself, less and less often.
                pause = _FIRST_PAUSE if download.done > before else min(_LONGEST_PAUSE, pause * 2)
                download.state = OFFLINE
                download.seen.clear()
                await self._changed(download)
                await asyncio.sleep(pause)
        if self.arrived is not None:
            try:
                download.model_id = await self.arrived(download)
            except Exception:
                logger.exception("A model has arrived but could not be looked at")
        download.state = DONE
        await self._changed(download)

    async def _fetch(self, download: Download) -> None:
        await _ask(download, partial(Path(download.folder).mkdir, parents=True, exist_ok=True))
        await self._compare(download)
        await _ask(download, _check_room, download)
        whole = 0
        for file in download.files:
            if not await _ask(download, _is_whole, file):
                await self._fetch_file(download, file, whole)
            whole += file.size
            download.count(whole)

    async def _compare(self, download: Download) -> None:
        """A file that was there already can be another version with the same length, or a damaged
        one. Its content is read once. When it is something else it stays as it is, and the model
        goes into a folder of its own."""
        for file in list(download.files):
            if not await _ask(download, os.path.lexists, file.place):
                continue
            if await _ask(download, _is_whole, file):
                if file.place in (*download.written, *download.checked):
                    continue
                download.state = CHECKING
                await self._say(download)
                if await _ask(download, _is_right, file):
                    download.checked.append(file.place)
                    continue
            real = await _ask(download, os.path.realpath, file.place)
            needed = {real, *await _ask(download, self._needed, download)}
            await _ask(download, _move_on, download, Path(file.place).parent, needed)
            download.done = await _ask(download, _there, download)
            return await self._compare(download)
        download.state = RUNNING
        self._save()

    async def _fetch_file(self, download: Download, file: Wanted, before: int) -> None:
        for _ in range(2):
            if await self._fetch_once(download, file, before):
                download.written.append(file.place)
                self._save()
                return
        raise _Damaged

    async def _fetch_once(self, download: Download, file: Wanted, before: int) -> bool:
        """Whether the file is whole and right now. A part that is wrong is removed."""
        part = Path(file.place + _PART)
        if await _ask(download, file_size, part) > _SLOW_TO_CHECK:
            download.state = CHECKING
            await self._say(download)
        there = _Part(part, file)
        # If a call times out, the normal close below cannot ask the silent drive
        # for anything. Let the worker close its own handle when it returns.
        use = partial(_ask, download, if_left=there.close)
        try:
            await use(there.open)
            if download.state != RUNNING:
                download.state = RUNNING
            await self._say(download)
            if there.size < file.size:
                address = self.hub.address(file.repo, file.revision, file.path)
                headers = {"Range": f"bytes={there.size}-"} if there.size else {}
                async with self.hub.client.stream("GET", address, headers=headers) as answer:
                    if answer.status_code == 416:
                        await use(there.begin_again)
                        return False
                    if answer.status_code >= 400:
                        raise refused(answer.status_code)
                    begins = answer.headers.get("content-range", "").startswith(f"bytes {there.size}-")
                    if there.size and (answer.status_code != 206 or not begins):
                        # It sends the whole file, whatever it was asked for.
                        await use(there.begin_again)
                    async for piece in answer.aiter_raw(_PIECE):
                        await use(there.add, piece)
                        download.count(before + there.size)
                        if time.monotonic() - self._told > _TELL_EVERY:
                            await use(partial(_check_room, download, exactly=False))
                            await self._say(download)
            if there.size < file.size:
                raise httpx.RemoteProtocolError("the file ended too early")
            return bool(await use(there.finish))
        finally:
            with suppress(drives.DriveSilent):
                await asyncio.shield(_ask(download, there.close))


class _Part:
    """The part of a file that is there, and its sum so far."""

    def __init__(self, path: Path, wanted: Wanted) -> None:
        self.path, self.wanted, self.size = path, wanted, 0
        self._sum = _sum_for(wanted)
        self.file: BinaryIO

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(self.path, "r+b" if self.path.exists() else "w+b")  # noqa: SIM115
        while piece := self._read():
            self._sum.update(piece)
            self.size += len(piece)
        if self.size > self.wanted.size:
            self.begin_again()

    def _read(self) -> bytes:
        drives.at(self.path)
        return self.file.read(_PIECE)

    def begin_again(self) -> None:
        self.file.seek(0)
        self.file.truncate()
        self.size = 0
        self._sum = _sum_for(self.wanted)

    def add(self, piece: bytes) -> None:
        if self.size + len(piece) > self.wanted.size:
            raise _Damaged
        # A slow drive lets one wait while it writes what came before.
        drives.at(self.path, _WRITING)
        self.file.write(piece)
        self._sum.update(piece)
        self.size += len(piece)

    def finish(self) -> bool:
        drives.at(self.path, _WRITING_ALL)
        self.file.flush()
        if self._sum.hexdigest() != self.wanted.sum.partition(":")[2]:
            self.begin_again()
            return False
        os.fsync(self.file.fileno())
        self.file.close()
        if os.path.lexists(self.wanted.place):
            raise _Taken
        os.replace(self.path, self.wanted.place)
        return True

    def close(self) -> None:
        if not hasattr(self, "file"):
            return
        try:
            self.file.close()
        except OSError:
            # The drive is gone, and what was not written yet with it.
            return


class _AwakeMac:
    """The Mac does not go to sleep by itself while it downloads, unless it runs on its battery."""

    async def __aenter__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._guard: KeepAwakeGuard | None = None
        if sys.platform != "darwin" and await asyncio.to_thread(fit.is_plugged_in):
            self._guard = KeepAwakeGuard("Hypergravity downloads a model")
            await asyncio.to_thread(self._guard.set_enabled, True)
        if sys.platform == "darwin" and fit.is_plugged_in():
            try:
                self._process = await asyncio.create_subprocess_exec(
                    "/usr/bin/caffeinate", "-i", "-w", str(os.getpid())
                )
            except OSError:
                return

    async def __aexit__(self, *_: object) -> None:
        if self._guard is not None:
            await asyncio.to_thread(self._guard.close)
        if self._process is not None and self._process.returncode is None:
            self._process.terminate()
            await self._process.wait()


async def _ask(
    download: Download, work: Callable[..., Any], *args: Any, if_left: Callable[[], None] | None = None
) -> Any:
    """Does something with its files. Raises `DriveSilent` when their drive hangs."""
    return await asyncio.to_thread(drives.ask, download.folder, work, *args, if_left=if_left)


# --- Files -------------------------------------------------------------------------------------


def _wanted(variant: Variant, file: RemoteFile, folder: Path) -> Wanted:
    # LM Studio looks for models in the folder itself, not in folders below.
    name = PurePosixPath(file.path).name
    return Wanted(variant.repo, variant.revision, file.path, file.size, file.sum, str(folder / name))


def _place_for(variant: Variant, folder: Path) -> Path:
    """`publisher/name`, as LM Studio does it. Another one when other files with these names are
    there, for example an older version."""
    names = [(PurePosixPath(f.path).name, f.size) for f in variant.files]
    return _first_free(_places(folder / variant.repo, variant.revision), names)


def _places(first: Path, revision: str) -> list[Path]:
    own = f"{first.name}-{revision[:7]}"
    return [first, first.with_name(own), *(first.with_name(f"{own}-{i}") for i in range(2, 100))]


def _first_free(places: list[Path], files: list[tuple[str, int]]) -> Path:
    """Where nothing with these names is, or only what may be the same."""
    for folder in places:
        there = [(folder / name, size) for name, size in files if os.path.lexists(folder / name)]
        if all(file_size(path) == size for path, size in there):
            return folder
    raise FileExistsError(errno.EEXIST, "there is a file in each of these folders", str(places[0]))


def _move_on(download: Download, folder: Path, needed: set[str]) -> None:
    """The next free folder for all files that were to go into this one. What was fetched already
    goes along, except for what another model needs where it is."""
    files = [f for f in download.files if Path(f.place).parent == folder]
    places = _places(folder.with_name(files[0].repo.split("/")[1]), files[0].revision)
    later = places[places.index(folder) + 1 :] if folder in places else places
    new = _first_free(later, [(Path(f.place).name, f.size) for f in files])
    new.mkdir(parents=True, exist_ok=True)
    for file in files:
        old, place = file.place, str(new / Path(file.place).name)
        if os.path.exists(old + _PART) and not os.path.lexists(place + _PART):
            os.replace(old + _PART, place + _PART)
        if old in download.written:
            download.written.remove(old)
            if os.path.realpath(old) not in needed and not os.path.lexists(place):
                os.replace(old, place)
                download.written.append(place)
        download.files[download.files.index(file)] = file._replace(place=place)
    if download.folder == str(folder):
        download.folder = str(new)


def _is_whole(file: Wanted) -> bool:
    return file_size(Path(file.place)) == file.size and Path(file.place).exists()


def _is_right(file: Wanted) -> bool:
    """Whether the file that is there has the content of the one on the site."""
    total = _sum_for(file)
    with open(file.place, "rb") as there:
        while piece := there.read(_PIECE):
            total.update(piece)
            drives.at(file.place)
    return total.hexdigest() == file.sum.partition(":")[2]


def _sum_for(file: Wanted) -> hashlib._Hash:
    """The site gives the sum of small files as git works it out."""
    if file.sum.startswith("sha256:"):
        return hashlib.sha256()
    total = hashlib.sha1(usedforsecurity=False)
    total.update(b"blob %d\0" % file.size)
    return total


def _there(download: Download) -> int:
    """Bytes that need not be fetched any more."""
    return sum(
        f.size if _is_whole(f) else min(f.size, file_size(Path(f.place + _PART))) for f in download.files
    )


def room_for(folder: Path) -> int:
    """Bytes that a download may take."""
    keep = KEEP_FREE if is_beside(folder, Path.home()) else KEEP_FREE_ELSEWHERE
    return free_on_disk(folder) - keep


def _check_room(download: Download, *, exactly: bool = True) -> None:
    """Other programs fill the disk too, so it is asked again and again. What macOS could clear away
    takes a moment to find out, and is only asked for when there seems to be no room."""
    folder = Path(download.folder)
    if drive_of(folder):
        raise OSError(errno.ENODEV, "The drive isn’t connected.")
    missing = download.total - download.done
    if not exactly and missing < shutil.disk_usage(folder).free - KEEP_FREE:
        return
    room = room_for(folder)
    if missing > room:
        raise NoRoom(words.no_room(missing, room))


def _reason(exc: OSError, download: Download) -> str:
    if isinstance(exc, drives.DriveSilent):
        return words.WHY_DRIVE_SILENT
    if drive_of(Path(download.folder)):
        return words.WHY_DRIVE
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return words.WHY_NO_ROOM
    return words.WHY_NOT_WRITABLE
