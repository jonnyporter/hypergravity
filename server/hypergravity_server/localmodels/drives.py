"""Drives outside of this Mac, and what to do when one of them hangs.

macOS still lists such a drive, but whoever asks it for a file waits, perhaps for good, and nothing
can end that. So what asks a drive for something runs in a thread of its own. When no answer comes,
that thread is left behind, and the drive counts as silent: nobody asks it for anything until the
thread comes back or the drive was plugged in again.
"""

from __future__ import annotations

import ctypes
import logging
import os
import random
import sys
import threading
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

from . import words

logger = logging.getLogger(__name__)

# How long one step may take. A drive that was asleep needs about ten seconds to answer.
PATIENCE = 20.0
# After so long somebody may ask a silent drive again, in case nothing else shows that it is back.
TRY_AGAIN = 300.0

_lock = threading.RLock()
# The drives that don't answer: what told them from others, and when to ask again.
_silent: dict[str, tuple[bytes, float]] = {}
_this_thread = threading.local()


class DriveSilent(OSError):
    def __init__(self, name: str) -> None:
        super().__init__(words.drive_silent(name))
        self.drive = name


class _LeftBehind(BaseException):
    """Ends a thread that nobody waits for any more."""


# What macOS says about one volume, `struct statfs`: its size, and where some of its parts are.
_SIZE, _ID, _FOLDER, _DEVICE = 2168, 48, 88, 1112
_NOWAIT = 2


def _folded(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def connected(*, exact: bool = False) -> dict[str, bytes]:
    """The drives that macOS lists, and what tells each from another one of the same name. It asks
    none of them, so nobody has to wait."""
    if sys.platform != "darwin":
        return {}
    lib = ctypes.CDLL(None)
    ask = getattr(lib, "getfsstat$INODE64", None) or lib.getfsstat
    room = ctypes.create_string_buffer(_SIZE * (max(0, ask(None, 0, _NOWAIT)) + 8))
    found = {}
    for number in range(max(0, ask(room, len(room), _NOWAIT))):
        volume = room.raw[number * _SIZE : (number + 1) * _SIZE]
        folder = os.fsdecode(volume[_FOLDER:_DEVICE].split(b"\0")[0])
        if folder.startswith("/Volumes/"):
            device = volume[_DEVICE:].split(b"\0")[0]
            name = folder.removeprefix("/Volumes/")
            found[name if exact else _folded(name)] = volume[_ID : _ID + 8] + device
    return found


def is_connected(name: str) -> bool:
    return _folded(name) in connected()


def name_of(path: Path | str) -> str:
    """The name of the drive that a path leads to, also through a link, or nothing for this Mac's
    own disk. Asks no drive."""
    whole = os.path.abspath(path)
    for _ in range(32):
        parts = whole.split("/")
        if len(parts) > 2 and parts[1] == "Volumes":
            return parts[2]
        here = ""
        for number, part in enumerate(parts[1:], 2):
            here = f"{here}/{part}"
            try:
                target = os.readlink(here)
            except OSError:
                continue
            whole = os.path.normpath(os.path.join(os.path.dirname(here), target, *parts[number:]))
            break
        else:
            return ""
    return ""


def silent(path: Path | str) -> str:
    """The name of the drive that a path leads to, while that one does not answer."""
    if not _silent:
        return ""
    name = name_of(path)
    with _lock:
        if name in _silent and connected().get(_folded(name)) != _silent[name][0]:
            # It was plugged in again since, or is gone.
            del _silent[name]
        return name if name in _silent else ""


def _may_try(name: str) -> bool:
    with _lock:
        volume, at = _silent.get(name, (b"", 0.0))
        if time.monotonic() < at:
            return False
        if volume:
            _silent[name] = (volume, time.monotonic() + TRY_AGAIN)
        return True


class _Asked:
    """Some work, and what it waits for at the moment."""

    def __init__(self, path: str) -> None:
        self.path, self.since, self.patience = path, time.monotonic(), PATIENCE
        self.done = threading.Event()
        self.is_left = False
        self.result: Any = None
        self.trouble: BaseException | None = None

    def run(self, work: Callable[..., Any], args: tuple[Any, ...]) -> None:
        _this_thread.asked = self
        try:
            self.result = work(*args)
        except BaseException as exc:
            self.trouble = exc
        with _lock:
            self.done.set()
            self.came_back()

    def came_back(self) -> None:
        """The last step is over, so its drive has answered, however late."""
        if _silent:
            with _lock:
                _silent.pop(name_of(self.path), None)


def at(path: Path | str, patience: float | None = None) -> None:
    """Said before each step that asks for a file, so that it is known where somebody waits. Raises
    `DriveSilent` for a drive that does not answer anyway. `patience` is for a step that may take
    longer than others."""
    asked: _Asked | None = getattr(_this_thread, "asked", None)
    if asked is not None:
        if asked.is_left:
            raise _LeftBehind
        asked.came_back()
    if (name := silent(path)) and not _may_try(name):
        raise DriveSilent(name)
    if asked is not None:
        asked.path, asked.patience = os.fspath(path), PATIENCE if patience is None else patience
        asked.since = time.monotonic()


def watch(work: Callable[..., Any], *args: Any, path: Path | str = "/") -> Any:
    """Does something that says with `at` what it asks for. Raises `DriveSilent` when a drive takes
    too long for one step, and leaves the work to itself."""
    asked = _Asked(os.fspath(path))
    threading.Thread(target=asked.run, args=(work, args), daemon=True, name="asks a drive").start()
    while not asked.done.wait(max(0.0, asked.since + asked.patience - time.monotonic())):
        with _lock:
            if asked.done.is_set() or time.monotonic() < asked.since + asked.patience:
                continue
            if name := name_of(asked.path):
                asked.is_left = True
                _silent[name] = (connected().get(_folded(name), b"gone"), time.monotonic() + TRY_AGAIN)
                logger.warning("A drive has not answered for %.0f seconds", asked.patience)
                raise DriveSilent(name)
            # This Mac's own disk. Nothing works without it, so there is nothing else to do.
            asked.since = time.monotonic()
    if asked.trouble is not None:
        raise asked.trouble
    return asked.result


def ask(path: Path | str, work: Callable[..., Any], *args: Any) -> Any:
    """Does one thing with a file or folder. Raises `DriveSilent` when its drive does not answer."""
    at(path)
    if getattr(_this_thread, "asked", None) is not None or not name_of(path):
        return work(*args)
    return watch(work, *args, path=path)


def is_there(path: Path | str) -> bool:
    try:
        return bool(ask(path, os.path.exists, path))
    except OSError:
        return False


def read_a_little(file: Path | str) -> None:
    """Reads a page from somewhere in a file, from the drive itself, to see whether it answers."""

    def read() -> None:
        with open(file, "rb", buffering=0) as there:
            if fcntl is not None and hasattr(fcntl, "F_NOCACHE"):
                fcntl.fcntl(there, fcntl.F_NOCACHE, 1)
            pages = os.fstat(there.fileno()).st_size // 4096
            offset = random.randrange(max(1, pages)) * 4096
            if hasattr(os, "pread"):
                os.pread(there.fileno(), 4096, offset)
            else:
                there.seek(offset)
                there.read(4096)

    ask(file, read)
