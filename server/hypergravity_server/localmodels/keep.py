"""Keeps what a model has read on the disk, so that nobody waits for it to be read again.

A model reads a few hundred tokens a second. What it knows about a conversation of 20,000 tokens
took it two minutes, but it is written to the disk and read back in under a second.

What was said can be worked out from these files. So only this user can open them, Time Machine
leaves them out, and they go when their session goes. They are large, and every byte that is
written wears the disk a little, so there is a limit for each day.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import plistlib
import re
import shutil
import sys
import time
import zlib
from contextlib import suppress
from pathlib import Path

from ..config import GIB, _write_private_file
from ..last_change import last_change
from .find import read_json

logger = logging.getLogger(__name__)

_SUFFIX = ".read"
# The note that a session was deleted.
_GONE = ".gone"
# After this time a session is seldom opened again, and the files are large.
_OLDEST = 14 * 24 * 3600
# So much stays free on the disk.
_DISK_RESERVE = 20 * GIB
# The disk of a Mac is made for several hundred times its size. This much each day is a small part.
_A_DAY = 60 * GIB


class Kept:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        # Bytes by the minute. Neither a restart nor deleting a session begins the day anew.
        self._usage = folder / "written.json"
        self._written = {
            int(minute): size for minute, size in read_json(self._usage).items()
            if minute.isdecimal() and type(size) is int
        }
        # Files whose content was checked since the helper started, and how they looked then.
        self._checked: dict[Path, tuple[int, ...]] = {}

    def _model(self, model: str) -> Path:
        return self.folder / hashlib.sha256(model.encode()).hexdigest()[:16]

    def find(self, model: str, conversation: str) -> Path | None:
        folder = self._model(model)
        try:
            if not folder.is_symlink() and not self._note(conversation).exists():
                for file in folder.glob(_pattern(conversation)):
                    if not file.is_symlink() and self._is_whole(file, model, conversation):
                        # The oldest go first, and this one is used.
                        os.utime(file)
                        self._checked[file] = _marks(file)
                        return file
                    file.unlink(missing_ok=True)
        except OSError:
            return None
        return None

    def _is_whole(self, file: Path, model: str, conversation: str) -> bool:
        """The whole content is read once. That takes a tenth of a second for each gigabyte."""
        if self._checked.pop(file, None) == _marks(file):
            return True
        return file.name == _name(file, model, conversation)

    def has_room(self, size: int, limit: int) -> bool:
        """Whether a file of this size can be kept now."""
        now = _minute()
        # What is written down for a time that is still to come is from a clock that was wrong.
        self._written = {m: size for m, size in self._written.items() if now - 24 * 60 < m <= now}
        if sum(self._written.values()) + size > _A_DAY:
            return False
        try:
            free = shutil.disk_usage(self.folder.parent).free
        except OSError:
            return False
        return 0 < limit >= size and free - size > _DISK_RESERVE

    def take(self, file: Path, model: str, conversation: str, limit: int) -> bool:
        """Moves a file here that an engine has written, and makes room for it."""
        folder = self._model(model)
        try:
            self._make_folder(folder)
            os.chmod(file, 0o600)
            size = file.stat().st_size
            has_room = self.has_room(size, limit)
            # The disk was used, whether the file is kept or not.
            self._written[_minute()] = self._written.get(_minute(), 0) + size
            _write_private_file(self._usage, json.dumps(self._written))
            if not size or not has_room:
                file.unlink(missing_ok=True)
                return False
            # On another volume this copies it, so a half copied file must not have the right name.
            place = folder / _name(file, model, conversation)
            half = place.with_suffix(".half")
            try:
                shutil.move(file, half)
                os.replace(half, place)
            finally:
                half.unlink(missing_ok=True)
            gone = self._note(conversation).exists()
            for older in folder.glob(_pattern(conversation)):
                if gone or older != place:
                    older.unlink(missing_ok=True)
            if gone:
                return False
            self._checked[place] = _marks(place)
        except OSError as exc:
            logger.warning("What was read could not be kept: %s", exc)
            file.unlink(missing_ok=True)
            return False
        self.clean(limit)
        return True

    def _make_folder(self, folder: Path) -> None:
        if not self.folder.exists():
            self.folder.mkdir(parents=True, mode=0o700)
            _leave_out_of_backups(self.folder)
        folder.mkdir(exist_ok=True, mode=0o700)

    def forget(self, conversation: str) -> None:
        """Its session is gone. An engine may still know it and be about to save it, so a note says
        that nothing of it may come back, also after a crash. `forgotten` takes the note away."""
        try:
            self._make_folder(self.folder)
            self._note(conversation).touch(mode=0o600)
        except OSError as exc:
            logger.warning("It could not be noted that a conversation is gone: %s", exc)
        self._remove(conversation)

    def forgotten(self, conversation: str) -> None:
        """No engine knows it any more."""
        self._remove(conversation)
        with suppress(OSError):
            self._note(conversation).unlink(missing_ok=True)

    def _note(self, conversation: str) -> Path:
        return self.folder / (_key(conversation) + _GONE)

    def _remove(self, conversation: str) -> None:
        for folder in self._models():
            for file in folder.glob(_pattern(conversation)):
                file.unlink(missing_ok=True)

    def clean(self, limit: int, *, restarting: bool = False) -> None:
        """Removes what is old, and the oldest when it is too much."""
        files: list[tuple[float, int, Path]] = []
        for note in self.folder.glob("*" + _GONE) if restarting else ():
            for file in self.folder.glob(f"*/{note.stem}.*"):
                file.unlink(missing_ok=True)
            note.unlink(missing_ok=True)
        for folder in self._models():
            for file in folder.iterdir():
                try:
                    stat = file.stat()
                except OSError:
                    continue
                is_whole = file.suffix == _SUFFIX
                if not restarting and not is_whole and time.time() - stat.st_mtime < 3600:
                    continue
                checked = re.fullmatch(r"[a-f0-9]{32}\.[a-f0-9]{8}\.read", file.name)
                if not checked or time.time() - stat.st_mtime > _OLDEST:
                    file.unlink(missing_ok=True)
                else:
                    files.append((stat.st_mtime, stat.st_size, file))
        used = 0
        for _, size, file in sorted(files, reverse=True):
            used += size
            if used > limit:
                file.unlink(missing_ok=True)
        for folder in self._models():
            try:
                folder.rmdir()
            except OSError:
                continue

    def size(self) -> int:
        return sum(f.stat().st_size for folder in self._models() for f in folder.iterdir() if f.exists())

    def _models(self) -> list[Path]:
        try:
            return [folder for folder in self.folder.iterdir() if folder.is_dir() and not folder.is_symlink()]
        except OSError:
            return []


def _leave_out_of_backups(folder: Path) -> None:
    """What `tmutil addexclusion` does, which can take ten seconds."""
    if sys.platform != "darwin":
        return
    name, value = b"com.apple.metadata:com_apple_backup_excludeItem", b"com.apple.backupd"
    marked = plistlib.dumps(value.decode(), fmt=plistlib.FMT_BINARY)
    try:
        ctypes.CDLL(None).setxattr(os.fsencode(folder), name, marked, len(marked), 0, 0)
    except (OSError, AttributeError, TypeError):
        return


def _minute() -> int:
    return int(time.time() // 60)


def _marks(file: Path) -> tuple[int, ...]:
    """What changes when somebody writes to the file."""
    stat = file.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, last_change(file, stat)


def _key(conversation: str) -> str:
    return hashlib.sha256(conversation.encode()).hexdigest()[:32]


def _pattern(conversation: str) -> str:
    return _key(conversation) + ".*" + _SUFFIX


def _name(file: Path, model: str, conversation: str) -> str:
    """With a sum of its content, so that a damaged file is never used. The sum is one that takes a
    tenth of a second for a gigabyte. It is no protection against somebody who changes files."""
    check = zlib.crc32(f"{model}\0{conversation}\0".encode())
    piece = bytearray(4 * 1024 * 1024)
    view = memoryview(piece)
    with file.open("rb", buffering=0) as data:
        while size := data.readinto(piece):
            check = zlib.crc32(view[:size], check)
    return _pattern(conversation).replace("*", f"{check:08x}")
