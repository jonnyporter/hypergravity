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
import logging
import os
import plistlib
import re
import shutil
import time
from collections import deque
from pathlib import Path

from ..config import GIB

logger = logging.getLogger(__name__)

_SUFFIX = ".read"
# After this time a session is seldom opened again, and the files are large.
_OLDEST = 14 * 24 * 3600
# So much stays free on the disk.
_DISK_RESERVE = 20 * GIB
# The disk of a Mac is made for several hundred times its size. This much each day is a small part.
_A_DAY = 60 * GIB


class Kept:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._written: deque[tuple[float, int]] = deque()

    def _place(self, model: str, conversation: str) -> Path:
        """`model` is everything that has to be the same for a file to be of use."""
        return self.folder / hashlib.sha256(model.encode()).hexdigest()[:16] / _file_name(conversation)

    def find(self, model: str, conversation: str) -> Path | None:
        file = self._place(model, conversation)
        try:
            # The oldest go first, and this one is used.
            os.utime(file)
        except OSError:
            return None
        return file

    def has_room(self, size: int, limit: int) -> bool:
        """Whether a file of this size can be kept now."""
        while self._written and self._written[0][0] < time.monotonic() - 24 * 3600:
            self._written.popleft()
        if sum(written for _, written in self._written) + size > _A_DAY:
            return False
        try:
            free = shutil.disk_usage(self.folder.parent).free
        except OSError:
            return False
        return 0 < limit >= size and free - size > _DISK_RESERVE

    def take(self, file: Path, model: str, conversation: str, limit: int) -> bool:
        """Moves a file here that an engine has written, and makes room for it."""
        place = self._place(model, conversation)
        try:
            self._make_folder(place.parent)
            os.chmod(file, 0o600)
            self._written.append((time.monotonic(), file.stat().st_size))
            # On another volume this copies it, so a half copied file must not have the right name.
            half = place.with_suffix(".half")
            shutil.move(file, half)
            os.replace(half, place)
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
        """Its session is gone."""
        for folder in self._models():
            (folder / _file_name(conversation)).unlink(missing_ok=True)

    def clean(self, limit: int) -> None:
        """Removes what is old, and the oldest when it is too much."""
        files: list[tuple[float, int, Path]] = []
        for folder in self._models():
            for file in folder.iterdir():
                try:
                    stat = file.stat()
                except OSError:
                    continue
                is_whole = file.suffix == _SUFFIX
                if not is_whole and time.time() - stat.st_mtime < 3600:
                    continue
                if not is_whole or time.time() - stat.st_mtime > _OLDEST:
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
    name, value = b"com.apple.metadata:com_apple_backup_excludeItem", b"com.apple.backupd"
    marked = plistlib.dumps(value.decode(), fmt=plistlib.FMT_BINARY)
    try:
        ctypes.CDLL(None).setxattr(os.fsencode(folder), name, marked, len(marked), 0, 0)
    except (OSError, AttributeError):
        return


def _file_name(conversation: str) -> str:
    if not re.fullmatch(r"[\w-]{1,80}", conversation):
        conversation = hashlib.sha256(conversation.encode()).hexdigest()[:32]
    return conversation + _SUFFIX
