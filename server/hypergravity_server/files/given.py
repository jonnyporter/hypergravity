"""Files that go along with a message: a contract, a table, a letter somebody got.

An app sends the file in parts before the message that names it. The message puts it where the agent works: into the folder
of a session that belongs to no project, otherwise into one beside the copies that only this session has, outside of the
project and of Git, so it is never among the changes and nothing takes it along by accident. It is always a copy. What the
person picked is not touched. The copies go with their session, except one that was worked on: that is a file of the person."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import stat
import sys
import time
import unicodedata
import uuid
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import disk_space, words
from . import text as texts
from .hiding import has_secret, looks_secret, seen, without_secrets
from .spots import Refused

if TYPE_CHECKING:
    from ..db import Database
    from ..models import SessionSummary

# An app sends 1 MB at a time. More than this is not taken at once.
MOST_AT_ONCE = 8 << 20
_LONGEST_NAME = 100
_MOST_TRIES = 1000
# A message can wait for a long time. After that the app has the file still, and sends it again.
_KEPT_SECONDS = 7 * 86_400
# A text that is longer than this isn't searched for keys.
_MOST_SEARCHED = 4 << 20
_ID = re.compile(r"[0-9a-f]{32}")
# For the agent, after the name.
HIDDEN = "The secret values in it are hidden."
# The tools of a model on this Mac that only look at one file.
GIVEN_READS = {"read_document", "read_file"}


def plain_name(name: str) -> str:
    """A name for the disk, as short as somebody can still read it. It never leads anywhere else."""
    name = unicodedata.normalize("NFC", name)
    name = "".join(" " if c in "/\\:" or c.isspace() else c for c in name if c.isspace() or unicodedata.category(c)[0] != "C")
    name = " ".join(name.split()).lstrip(". ") or "File"
    stem, end = os.path.splitext(name)
    if len(end) > 12:
        stem, end = name, ""
    while len((stem + end).encode()) > 2 * _LONGEST_NAME or len(stem + end) > _LONGEST_NAME:
        stem = stem[:-1]
    return stem.rstrip() + end


def is_coming(named: dict[str, Any]) -> bool:
    """An app has sent it, and no message has it yet."""
    return bool(named.get("id")) and not named.get("source")


class Given:
    def __init__(self, database: Database) -> None:
        self._db = database
        self._locks: dict[str, asyncio.Lock] = {}

    @cached_property
    def root(self) -> Path:
        return Path(os.path.realpath(self._db.db_path.parent)) / "given"

    @property
    def _coming(self) -> Path:
        return self.root / "coming"

    def folder(self, session_id: str) -> str:
        """Where the files of a session lie that works in a project."""
        return str(self.root / session_id)

    def place_of(self, session_id: str, path: str) -> tuple[str, str] | None:
        """The folder and the name in it when `path` is one of these files. Everybody else's lead nowhere."""
        if not os.path.isabs(path) or "\0" in path:
            return None
        above, name = os.path.split(os.path.normpath(path))
        folder = self.folder(session_id)
        return (folder, name) if name and os.path.realpath(above) == folder else None

    # ---------------------------------------------------------------- from an app

    async def begin(self, name: str, size: int) -> dict[str, Any]:
        shown, id = plain_name(name), uuid.uuid4().hex

        def make() -> None:
            free = disk_space.free_bytes(self.root)
            if free is not None and size > (room := max(0, free - disk_space.MIN_FREE)):
                raise Refused(413, words.given_no_room(shown, size, room))
            os.makedirs(self._coming / id, mode=0o700)
            (self._coming / id / "part").touch(mode=0o600)
            _write(self._coming / id / "about.json", {
                "name": shown, "size": size, "called": os.path.basename(name),
            })

        await asyncio.to_thread(make)
        return await self.add(id, 0, b"")

    async def add(self, id: str, at: int, data: bytes) -> dict[str, Any]:
        """What is there already may come again, since the answer to it can get lost. An app goes on at `has`."""

        def write() -> dict[str, Any]:
            about = self._about(id)
            if "taken" in about:
                return _told(id, about, about["size"])
            part = self._coming / id / "part"
            has = os.path.getsize(part)
            if at <= has < at + len(data):
                if at + len(data) > about["size"]:
                    raise Refused(400, words.given_gone(about["name"]))
                with open(part, "ab") as there:
                    there.write(data[has - at :])
                has = at + len(data)
            if has == about["size"] and "hides" not in about:
                about["hides"] = _holds_keys(part, about)
                _write(self._coming / id / "about.json", about)
            return _told(id, about, has)

        async with self._lock(id):
            return await asyncio.to_thread(write)

    async def drop(self, id: str) -> None:
        """The person has taken it off the message again."""
        async with self._lock(id):
            if "taken" not in await asyncio.to_thread(self._about, id):
                await asyncio.to_thread(shutil.rmtree, self._coming / id, ignore_errors=True)
        self._locks.pop(id, None)

    def _lock(self, id: str) -> asyncio.Lock:
        return self._locks.setdefault(id, asyncio.Lock())

    def _about(self, id: str) -> dict[str, Any]:
        found = _read(self._coming / id / "about.json") if _ID.fullmatch(id) else None
        if found is None:
            raise Refused(404, words.given_gone(""))
        return found

    # ---------------------------------------------------------------- with a message

    async def take(self, session: SessionSummary, named: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """Puts what a message names where its agent works. The same message again finds it there."""
        return [await self._take(session, one) if is_coming(one) else dict(one) for one in named]

    async def _take(self, session: SessionSummary, named: dict[str, Any]) -> dict[str, Any]:
        id, name = str(named["id"]), plain_name(str(named.get("title") or ""))

        def put() -> dict[str, Any]:
            about = self._about(id)
            if "taken" in about:
                if about["taken"] != session.id:
                    raise Refused(404, "")
                return dict(about["told"])
            part = self._coming / id / "part"
            if "hides" not in about:
                raise Refused(409, "")
            shown = about["name"]
            if about["hides"]:
                part.write_text(_masked(about, part.read_bytes()), encoding="utf-8", newline="\n")
                stem, end = os.path.splitext(shown)
                shown = f"{stem} (secrets hidden){'.txt' if looks_secret(about['called']) else end}"
            if session.without_project:
                folder = session.workspace_path
                os.makedirs(folder, exist_ok=True)
            else:
                folder = self.folder(session.id)
                os.makedirs(folder, mode=0o700, exist_ok=True)
            full = _put(part, folder, shown)
            now = os.stat(full)
            record = _read(self.root / f"{session.id}.json") or {"folder": folder, "files": []}
            record["files"].append([os.path.basename(full), now.st_size, now.st_mtime_ns])
            _write(self.root / f"{session.id}.json", record)
            told = {
                "kind": "file", "title": os.path.basename(full), "text": HIDDEN if about["hides"] else "", "size": now.st_size,
                "source": os.path.basename(full) if session.without_project else full, "id": id,
            }
            _write(self._coming / id / "about.json", {**about, "taken": session.id, "told": told})
            return told

        async with self._lock(id):
            try:
                return await asyncio.to_thread(put)
            except Refused as exc:
                raise Refused(exc.status, words.given_gone(name)) from exc

    async def untouched(self, session: SessionSummary) -> set[str]:
        """Names in its folder that only came along with a message. What somebody has worked on since is not among them."""
        record = await asyncio.to_thread(_read, self.root / f"{session.id}.json")
        if record is None or record["folder"] != session.workspace_path:
            return set()
        return await asyncio.to_thread(lambda: {name for name, *was in record["files"] if _is_as_it_was(record["folder"], name, was)})

    # ---------------------------------------------------------------- afterwards

    async def follow(self, session_id: str, other: str) -> None:
        """For a session that goes on from this one with the same messages: copies of its own."""
        here, there = self.folder(session_id), self.folder(other)
        if not await asyncio.to_thread(os.path.isdir, here):
            return
        if sys.platform != "darwin":
            try:
                await asyncio.to_thread(shutil.copytree, here, there, symlinks=True)
            except OSError:
                return
            return await self._db.given_moved(session_id, other)
        copied = await asyncio.create_subprocess_exec("/bin/cp", "-Rc", here, there, stderr=asyncio.subprocess.DEVNULL)
        if await copied.wait() == 0:
            await self._db.given_moved(session_id, other)

    async def keep(self, session_id: str) -> None:
        """Its folder has become a project of the person, with all that is in it."""
        await asyncio.to_thread((self.root / f"{session_id}.json").unlink, missing_ok=True)

    async def sweep(self) -> None:
        """Takes away what belongs to no session any more, and what was sent and never became part of a message."""

        def look() -> list[str]:
            for one in _listed(self._coming):
                about = self._coming / one / "about.json"
                if not about.exists() or time.time() - about.stat().st_mtime > _KEPT_SECONDS:
                    shutil.rmtree(self._coming / one, ignore_errors=True)
            return sorted({one.removesuffix(".json") for one in _listed(self.root)} - {"coming"})

        for id in await asyncio.to_thread(look):
            if await self._db.needs_given(id):
                continue
            record = await asyncio.to_thread(_read, self.root / f"{id}.json") or {"folder": "", "files": []}
            if record["folder"] and await self._db.has_session_in(record["folder"]):
                continue  # Another one works there with the same files.

            def clear(id: str = id, record: dict[str, Any] = record) -> None:
                for name, *was in record["files"]:
                    if _is_as_it_was(record["folder"], name, was):
                        os.unlink(os.path.join(record["folder"], name))
                shutil.rmtree(self.folder(id), ignore_errors=True)
                (self.root / f"{id}.json").unlink(missing_ok=True)

            await asyncio.to_thread(clear)


def _told(id: str, about: dict[str, Any], has: int) -> dict[str, Any]:
    return {"id": id, "name": about["name"], "size": about["size"], "has": has, "hides_values": bool(about.get("hides"))}


def _text_of(part: Path) -> str | None:
    if os.path.getsize(part) > _MOST_SEARCHED:
        return None
    try:
        return texts.read(part.read_bytes())[0]
    except texts.NotText:
        return None


def _holds_keys(part: Path, about: dict[str, Any]) -> bool:
    if looks_secret(about["called"]):
        return True
    text = _text_of(part)
    return text is not None and has_secret(text)


def _masked(about: dict[str, Any], data: bytes) -> str:
    """As everybody but the person sees such a file: the names, and no value."""
    return seen(about["called"], data) if looks_secret(about["called"]) else without_secrets(texts.read(data)[0])


def _put(part: Path, folder: str, name: str) -> str:
    """Never on top of another file, whoever made it."""
    stem, end = os.path.splitext(name)
    for number in range(1, _MOST_TRIES):
        full = os.path.join(folder, name if number == 1 else f"{stem} {number}{end}")
        try:
            try:
                os.link(part, full)
            except FileExistsError:
                raise
            except OSError:  # Another drive, or one that has no links.
                with open(part, "rb") as here, open(full, "xb") as there:
                    shutil.copyfileobj(here, there, 1 << 20)
        except FileExistsError:
            continue
        part.unlink()
        return full
    raise Refused(409, "")


def _is_as_it_was(folder: str, name: str, was: list[int]) -> bool:
    try:
        now = os.lstat(os.path.join(folder, name))
    except OSError:
        return False
    return stat.S_ISREG(now.st_mode) and [now.st_size, now.st_mtime_ns] == was


def _listed(folder: Path) -> list[str]:
    try:
        return os.listdir(folder)
    except OSError:
        return []


def _read(path: Path) -> dict[str, Any] | None:
    try:
        found = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def _write(path: Path, about: dict[str, Any]) -> None:
    beside = path.with_name(path.name + ".new")
    beside.write_text(json.dumps(about, ensure_ascii=False), encoding="utf-8")
    os.replace(beside, path)
