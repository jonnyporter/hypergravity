"""Drives outside of this Mac, and what to do when one of them hangs.

macOS still lists such a drive, but whoever asks it for a file waits, perhaps for good, and nothing
can end that. So what asks a drive for something runs in a thread of its own. When no answer comes,
that thread is left behind, and the drive counts as silent: nobody asks it for anything until the
thread comes back or the drive was plugged in again.

On the Mac their folders are in `/Volumes`. On Windows it is every letter that is not a disk of the
computer itself, such as `E:`, and every folder of another computer, such as `\\\\server\\share`. On
Linux it is what was mounted where people see it.
"""

from __future__ import annotations

import ctypes
import logging
import os
import random
import re
import sys
import threading
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

from .. import own_folders as folders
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
        there = _letters() if sys.platform == "win32" else {Path(at).name: mark for at, mark in _mounts().items()}
        return {name if exact else _folded(name): mark for name, mark in there.items()}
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


def _letters() -> dict[str, bytes]:
    """The letters of Windows that are not a disk of its own, each with the device it stands for."""
    if sys.platform != "win32":
        return {}
    kernel, found = ctypes.windll.kernel32, {}
    there, device = kernel.GetLogicalDrives(), ctypes.create_unicode_buffer(1024)
    for number in range(26):
        name = f"{chr(65 + number)}:"
        if there >> number & 1 and not folders.is_own_disk(name):
            is_known = kernel.QueryDosDeviceW(ctypes.c_wchar_p(name), device, len(device))
            found[name] = device.value.encode("utf-8", "replace") if is_known else b"drive"
    return found


def _mounts() -> dict[str, bytes]:
    """The folders where Linux shows what somebody plugged in or connected, each with its device."""
    try:
        lines = Path("/proc/self/mounts").read_text("utf-8", "surrogateescape").splitlines()
    except OSError:
        return {}
    found = {}
    for device, at, *_ in (line.split(" ") for line in lines if line.count(" ") > 1):
        at = re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), at)
        if at.startswith(_SHOWN_IN):
            found[at] = device.encode("utf-8", "surrogateescape")
    return found


_SHOWN_IN = ("/run/media/", "/media/", "/mnt/")


def outside(whole: str) -> str:
    """The name of the drive that a whole path lies on, or nothing for a disk of this computer. Only reads the path."""
    if sys.platform == "win32":
        place = whole.replace("/", "\\")
        if place.startswith(("\\\\?\\", "\\\\.\\")):
            place = "\\\\" + place[8:] if place[4:8].upper() == "UNC\\" else place[4:]
        name = os.path.splitdrive(place)[0]
        if name.startswith("\\\\"):
            return name.rstrip("\\")
        return name.upper() if len(name) == 2 and not folders.is_own_disk(name) else ""
    parts = whole.split("/")
    if len(parts) > 2 and parts[1] == "Volumes":
        return parts[2]
    if sys.platform == "darwin" or not whole.startswith(_SHOWN_IN):
        return ""
    for at in _mounts():
        if whole == at or whole.startswith(at + "/"):
            return Path(at).name
    # `/run/media/ada/Backup` is only there while that drive is.
    deep = 4 if parts[1] == "run" else 3
    return parts[deep] if parts[1] != "mnt" and len(parts) > deep else ""


def folder_of(name: str) -> str:
    """Where the files of a drive with this name are."""
    if sys.platform == "win32":
        return f"{name}\\"
    if sys.platform != "darwin":
        for at in _mounts():
            if _folded(Path(at).name) == _folded(name):
                return at
    return f"/Volumes/{name}"


def volume_of(name: str) -> bytes | None:
    """What tells this drive from another one of the same name, while it is connected. Nobody can tell whether a folder
    of another computer is there without asking it, so it always counts as connected."""
    return b"share" if sys.platform == "win32" and name.startswith("\\\\") else connected().get(_folded(name))


def is_connected(name: str) -> bool:
    return volume_of(name) is not None


def link_target(path: str) -> str:
    """Where a link of Windows leads, or nothing for all else. To ask what a path is takes a fifth of the time that
    it takes to open it."""
    if sys.platform != "win32":
        return ""
    attributes, is_link = ctypes.windll.kernel32.GetFileAttributesW(ctypes.c_wchar_p(path)), 0x400
    if attributes == -1 or not attributes & is_link:
        return ""
    try:
        return os.readlink(path)
    except OSError:
        # What a cloud drive keeps is marked in the same way.
        return ""


def _with_links(path: Path | str) -> str:
    """The same as `name_of`, where paths have letters."""
    whole = os.path.abspath(path)
    for _ in range(32):
        if name := outside(whole):
            return name
        top, rest = os.path.splitdrive(whole)
        parts = [part for part in rest.split("\\") if part]
        for number in range(1, len(parts) + 1):
            here = "\\".join([top, *parts[:number]])
            if not (target := link_target(here)):
                continue
            whole = os.path.normpath(os.path.join(os.path.dirname(here), target, *parts[number:]))
            break
        else:
            return ""
    return ""


def name_of(path: Path | str) -> str:
    """The name of the drive that a path leads to, also through a link, or nothing for this Mac's
    own disk. Asks no drive."""
    if sys.platform == "win32":
        return _with_links(path)
    whole = os.path.abspath(path)
    for _ in range(32):
        parts = whole.split("/")
        if name := outside(whole):
            return name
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
        if name in _silent and volume_of(name) != _silent[name][0]:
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

    def __init__(self, path: str, if_left: Callable[[], None] | None) -> None:
        self.if_left = if_left
        self.path, self.since, self.patience = path, time.monotonic(), PATIENCE
        self.done = threading.Event()
        self.is_left = False
        self.result: Any = None
        self.trouble: BaseException | None = None

    def run(self, work: Callable[..., Any], args: tuple[Any, ...]) -> None:
        _this_thread.asked = self
        try:
            self.result = work(*args)
        except BaseException as exc:  # noqa: BLE001 - pass worker failures to the waiting thread
            self.trouble = exc
        with _lock:
            self.done.set()
            if not self.is_left or self.if_left is None:
                self.came_back()
                return
        # Only this thread can safely close a file it was still writing to.
        # A flush may block again. Keep it out of the lock and leave the
        # drive marked silent until cleanup finishes.
        try:
            self.if_left()
        finally:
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


def watch(
    work: Callable[..., Any], *args: Any, path: Path | str = "/", if_left: Callable[[], None] | None = None
) -> Any:
    """Does something that says with `at` what it asks for. Raises `DriveSilent` when a drive takes
    too long for one step. In that case the worker runs `if_left` when the step finally ends."""
    asked = _Asked(os.fspath(path), if_left)
    threading.Thread(target=asked.run, args=(work, args), daemon=True, name="asks a drive").start()
    while not asked.done.wait(max(0.0, asked.since + asked.patience - time.monotonic())):
        with _lock:
            if asked.done.is_set() or time.monotonic() < asked.since + asked.patience:
                continue
            if name := name_of(asked.path):
                asked.is_left = True
                _silent[name] = (volume_of(name) or b"gone", time.monotonic() + TRY_AGAIN)
                logger.warning("A drive has not answered for %.0f seconds", asked.patience)
                raise DriveSilent(name)
            # This Mac's own disk. Nothing works without it, so there is nothing else to do.
            asked.since = time.monotonic()
    if asked.trouble is not None:
        raise asked.trouble
    return asked.result


def ask(
    path: Path | str, work: Callable[..., Any], *args: Any, if_left: Callable[[], None] | None = None
) -> Any:
    """Does one thing with a file or folder. Raises `DriveSilent` when its drive does not answer."""
    at(path)
    if getattr(_this_thread, "asked", None) is not None or not name_of(path):
        return work(*args)
    return watch(work, *args, path=path, if_left=if_left)


def is_there(path: Path | str) -> bool:
    try:
        return bool(ask(path, os.path.exists, path))
    except OSError:
        return False


def read_a_little(file: Path | str) -> None:
    """Reads a page from somewhere in a file, from the drive itself, to see whether it answers."""

    def read() -> None:
        with open(file, "rb", buffering=0) as there:
            pages = os.fstat(there.fileno()).st_size // 4096
            offset = random.randrange(max(1, pages)) * 4096
            if fcntl is not None and hasattr(fcntl, "F_NOCACHE") and hasattr(os, "pread"):
                fcntl.fcntl(there, fcntl.F_NOCACHE, 1)
                os.pread(there.fileno(), 4096, offset)
            else:
                there.seek(offset)
                there.read(4096)

    ask(file, read)
