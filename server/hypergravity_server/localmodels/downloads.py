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
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, NamedTuple

import httpx

from ..config import _write_private_file
from . import fit, words
from .find import drive_of, read_json
from .hub import Hub, HubError, Offer, RemoteFile, Variant, refused
from .mac import free_on_disk, is_beside

logger = logging.getLogger(__name__)

_FILE = "downloads.json"
_PART = ".part"
_PIECE = 1024 * 1024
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
                 "why", "helper_of", "written")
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
            download.done = await asyncio.to_thread(_there, download)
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
                place = await asyncio.to_thread(_place_for, one, folder)
                files += [_wanted(one, file, place) for file in one.files]
        download = Download(
            id=uuid.uuid4().hex[:12], repo=variant.repo, variant=variant.name, title=offer.title,
            folder=str(Path(files[0].place).parent), family=variant.found.family,
            params=variant.found.params, quant=variant.found.quant, helper_of=helper_of,
            # The small ones first. They say what the model is.
            files=sorted(files, key=lambda f: f.size),
        )
        download.done = await asyncio.to_thread(_there, download)
        await asyncio.to_thread(_check_room, download)
        # Two calls at once may have come this far.
        if there := self.of(variant.repo, variant.name):
            return there
        self.all = [d for d in self.all if (d.repo, d.variant) != (variant.repo, variant.name)]
        self.all.append(download)
        self._next()
        await self._changed(download)
        return download

    async def pause(self, download: Download) -> None:
        if download.state in ACTIVE:
            await self._stop(download)
            download.state = PAUSED
            await self._changed(download)
            self._next()

    async def resume(self, download: Download) -> None:
        if download.state in (PAUSED, FAILED):
            download.done = await asyncio.to_thread(_there, download)
            await asyncio.to_thread(_check_room, download)
            download.state, download.why = WAITING, ""
            self._next()
            await self._changed(download)

    async def cancel(self, download: Download) -> None:
        """Removes what was fetched, and nothing else."""
        await self._stop(download)
        if download in self.all:
            self.all.remove(download)
        if download.state != DONE:
            await asyncio.to_thread(_remove, download)
        download.state = CANCELLED
        await self._changed(download)
        self._next()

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
        await asyncio.to_thread(Path(download.folder).mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(_check_room, download)
        whole = 0
        for file in download.files:
            if not await asyncio.to_thread(_is_whole, file):
                await self._fetch_file(download, file, whole)
            whole += file.size
            download.count(whole)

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
        if _size(part) > _SLOW_TO_CHECK:
            download.state = CHECKING
            await self._say(download)
        there = await asyncio.to_thread(_Part, part, file)
        try:
            if download.state != RUNNING:
                download.state = RUNNING
            await self._say(download)
            if there.size < file.size:
                address = self.hub.address(file.repo, file.revision, file.path)
                headers = {"Range": f"bytes={there.size}-"} if there.size else {}
                async with self.hub.client.stream("GET", address, headers=headers) as answer:
                    if answer.status_code == 416:
                        await asyncio.to_thread(there.begin_again)
                        return False
                    if answer.status_code >= 400:
                        raise refused(answer.status_code)
                    begins = answer.headers.get("content-range", "").startswith(f"bytes {there.size}-")
                    if there.size and (answer.status_code != 206 or not begins):
                        # It sends the whole file, whatever it was asked for.
                        await asyncio.to_thread(there.begin_again)
                    async for piece in answer.aiter_raw(_PIECE):
                        await asyncio.to_thread(there.add, piece)
                        download.count(before + there.size)
                        if time.monotonic() - self._told > _TELL_EVERY:
                            await asyncio.to_thread(_check_room, download, exactly=False)
                            await self._say(download)
            if there.size < file.size:
                raise httpx.RemoteProtocolError("the file ended too early")
            return await asyncio.to_thread(there.finish)
        finally:
            await asyncio.shield(asyncio.to_thread(there.close))


class _Part:
    """The part of a file that is there, and its sum so far."""

    def __init__(self, path: Path, wanted: Wanted) -> None:
        self.path, self.wanted, self.size = path, wanted, 0
        self._begin()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file: BinaryIO = open(path, "r+b" if path.exists() else "w+b")  # noqa: SIM115
        while piece := self.file.read(_PIECE):
            self._sum.update(piece)
            self.size += len(piece)
        if self.size > wanted.size:
            self.begin_again()

    def _begin(self) -> None:
        # The site gives the sum of small files as git works it out.
        kind = self.wanted.sum.partition(":")[0]
        self._sum = hashlib.sha256() if kind == "sha256" else hashlib.sha1(usedforsecurity=False)
        if kind != "sha256":
            self._sum.update(b"blob %d\0" % self.wanted.size)

    def begin_again(self) -> None:
        self.file.seek(0)
        self.file.truncate()
        self.size = 0
        self._begin()

    def add(self, piece: bytes) -> None:
        if self.size + len(piece) > self.wanted.size:
            raise _Damaged
        self.file.write(piece)
        self._sum.update(piece)
        self.size += len(piece)

    def finish(self) -> bool:
        self.file.flush()
        if self._sum.hexdigest() != self.wanted.sum.partition(":")[2]:
            self.begin_again()
            return False
        os.fsync(self.file.fileno())
        self.file.close()
        os.replace(self.path, self.wanted.place)
        return True

    def close(self) -> None:
        try:
            self.file.close()
        except OSError:
            # The drive is gone, and what was not written yet with it.
            return


class _AwakeMac:
    """The Mac does not go to sleep by itself while it downloads, unless it runs on its battery."""

    async def __aenter__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        if fit.is_plugged_in():
            try:
                self._process = await asyncio.create_subprocess_exec(
                    "/usr/bin/caffeinate", "-i", "-w", str(os.getpid())
                )
            except OSError:
                return

    async def __aexit__(self, *_: object) -> None:
        if self._process is not None and self._process.returncode is None:
            self._process.terminate()
            await self._process.wait()


# --- Files -------------------------------------------------------------------------------------


def _wanted(variant: Variant, file: RemoteFile, folder: Path) -> Wanted:
    # LM Studio looks for models in the folder itself, not in folders below.
    name = PurePosixPath(file.path).name
    return Wanted(variant.repo, variant.revision, file.path, file.size, file.sum, str(folder / name))


def _place_for(variant: Variant, folder: Path) -> Path:
    """`publisher/name`, as LM Studio does it. Another one when other files with these names are
    there, for example an older version."""
    place = folder / variant.repo
    names = [(PurePosixPath(f.path).name, f.size) for f in variant.files]
    if any((place / name).exists() and _size(place / name) != size for name, size in names):
        return place.with_name(f"{place.name}-{variant.revision[:7]}")
    return place


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _is_whole(file: Wanted) -> bool:
    return _size(Path(file.place)) == file.size and Path(file.place).exists()


def _there(download: Download) -> int:
    """Bytes that need not be fetched any more."""
    return sum(
        f.size if _is_whole(f) else min(f.size, _size(Path(f.place + _PART))) for f in download.files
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
        raise OSError(errno.ENODEV, "the drive is not connected")
    missing = download.total - download.done
    if not exactly and missing < shutil.disk_usage(folder).free - KEEP_FREE:
        return
    room = room_for(folder)
    if missing > room:
        raise NoRoom(words.no_room(missing, room))


def _reason(exc: OSError, download: Download) -> str:
    if drive_of(Path(download.folder)):
        return words.WHY_DRIVE
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return words.WHY_NO_ROOM
    return words.WHY_NOT_WRITABLE


def _remove(download: Download) -> None:
    for file in download.files:
        Path(file.place + _PART).unlink(missing_ok=True)
        if file.place in download.written:
            Path(file.place).unlink(missing_ok=True)
    for folder in {Path(file.place).parent for file in download.files}:
        with suppress(OSError):
            for empty in (folder, folder.parent):
                (empty / ".DS_Store").unlink(missing_ok=True)
                empty.rmdir()
