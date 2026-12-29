"""Reads files, and swaps a new version in so that nobody ever sees half of it and nobody's work gets lost."""

from __future__ import annotations

import ctypes
import errno
import os
import secrets
import stat
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

from .. import words
from ..config import get_db_path, is_config_file
from .spots import Refused, Spot, find, held, parts_of, plain, refused
from .text import unseen

_libc = ctypes.CDLL(None, use_errno=True) if os.name != "nt" else None
_HAS_RENAMEATX = sys.platform == "darwin" and _libc is not None and hasattr(_libc, "renameatx_np")
_HAS_FCOPYFILE = sys.platform == "darwin" and _libc is not None and hasattr(_libc, "fcopyfile")
_HAS_FCLONEFILEAT = sys.platform == "darwin" and _libc is not None and hasattr(_libc, "fclonefileat")
_HAS_FGETXATTR = sys.platform == "darwin" and _libc is not None and hasattr(_libc, "fgetxattr")
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)
_SWAP, _ONLY_NEW = 2, 4
_RIGHTS, _ABOUT, _ATTRIBUTES, _CONTENT = 1, 2, 4, 8
# Hands everything written so far to the disk before anything that comes after it.
_BARRIER = 85
_QUARANTINE = b"com.apple.quarantine"
_LOCKED = (
    getattr(stat, "UF_IMMUTABLE", 0)
    | getattr(stat, "UF_APPEND", 0)
    | getattr(stat, "SF_IMMUTABLE", 0)
    | getattr(stat, "SF_APPEND", 0)
)
# Many programs empty a file and then fill it. Whoever reads in between waits a moment for the rest.
_FRESH_NS, _PAUSE = 20_000_000, 0.01


class Changed(Exception):
    """Somebody else wrote while we were about to. What they wrote is there, and nothing of ours."""


Stamp = tuple[int, int, int, int]


@dataclass(frozen=True)
class Found:
    # `None` when it is larger than what was asked for.
    data: bytes | None
    size: int
    stamp: Stamp
    can_write: bool


def stamp(about: os.stat_result) -> Stamp:
    """Stays the same as long as nobody writes. A new name does not count."""
    return about.st_dev, about.st_ino, about.st_size, about.st_mtime_ns


def read(spot: Spot, most: int) -> Found:
    with held(spot) as folder, _opened(folder, spot.name, full_path=spot.full) as file:
        about = os.fstat(file)
        if not stat.S_ISREG(about.st_mode):
            raise Refused(404, words.NOT_A_FILE)
        try:
            for _ in range(10):
                if not 0 <= time.time_ns() - about.st_mtime_ns < _FRESH_NS:
                    break
                time.sleep(_PAUSE)
                before, about = about, os.fstat(file)
                if stamp(before) == stamp(about) and about.st_size:
                    break
            data: bytes | None = None
            for _ in range(5):
                if about.st_size > most:
                    data = None
                    break
                data = _all_of(file, most)
                before, about = about, os.fstat(file)
                if stamp(before) == stamp(about):
                    break
        except OSError as exc:
            raise refused(exc) from exc
        if folder < 0:
            can_write = os.access(spot.full, os.W_OK) and os.access(os.path.dirname(spot.full), os.W_OK)
        else:
            can_write = not (getattr(about, "st_flags", 0) & _LOCKED) and all(
                os.access(name, os.W_OK, dir_fd=folder, follow_symlinks=False) for name in (spot.name, ".")
            )
        return Found(data, about.st_size, stamp(about), can_write)


def replace(spot: Spot, data: bytes, found: Found) -> Stamp:
    """Puts these bytes in the place of those that were found, with everything else as it was: mode, owner,
    rights, attributes and the day it was made. Raises `Changed` when they are not there any more."""
    if os.name == "nt":
        with held(spot) as folder, _opened(folder, spot.name, full_path=spot.full) as old:
            about = os.fstat(old)
            if stamp(about) != found.stamp:
                raise Changed
        parent = Path(spot.full).parent
        tmp = parent / f".hyg-{secrets.token_hex(8)}"
        new = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
        try:
            try:
                _fill(new, data)
                made = os.fstat(new)
            finally:
                os.close(new)
            if stamp(os.stat(spot.full, follow_symlinks=False)) != found.stamp:
                raise Changed
            os.replace(tmp, spot.full)
            return stamp(made)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    with held(spot) as folder, _opened(folder, spot.name, full_path=spot.full) as old:
        about = os.fstat(old)
        if stamp(about) != found.stamp:
            raise Changed
        with _workshop(folder) as (place, name):
            new = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600, dir_fd=place)
            try:
                _like(old, about, new)
                _fill(new, data)
                os.fchmod(new, stat.S_IMODE(about.st_mode))
                made = os.fstat(new)
                if (made.st_uid, made.st_gid, made.st_mode) != (about.st_uid, about.st_gid, about.st_mode):
                    raise Refused(403, words.FILE_NOT_ALLOWED)
                _swap_in(place, name, folder, spot.name, stamp(made), found.stamp)
                return stamp(made)
            finally:
                os.close(new)


def make(spot: Spot, data: bytes, *, is_private: bool = False) -> Stamp:
    """A new file, or nothing when there is one with this name already."""
    if os.name == "nt":
        if os.path.lexists(spot.full):
            raise Refused(400, words.NAME_IS_TAKEN)
        new = os.open(spot.full, os.O_RDWR | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600 if is_private else 0o666)
        try:
            _fill(new, data)
            return stamp(os.fstat(new))
        finally:
            os.close(new)
    how = os.O_RDWR | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW
    with held(spot) as folder, _workshop(folder) as (place, name):
        new = os.open(name, how, 0o600 if is_private else 0o666, dir_fd=place)
        try:
            _fill(new, data)
            _rename(place, name, folder, spot.name, _ONLY_NEW)
            return stamp(os.fstat(new))
        finally:
            os.close(new)


def make_folder(spot: Spot) -> None:
    with held(spot) as folder:
        try:
            if folder < 0:
                os.mkdir(spot.full)
            else:
                os.mkdir(spot.name, dir_fd=folder)
        except OSError as exc:
            raise refused(exc) from exc


def move(spot: Spot, to: Spot) -> None:
    """Gives it another name, and never puts it over something else."""
    with held(spot) as folder, held(to) as other:
        try:
            if folder < 0 or other < 0:
                if os.path.lexists(to.full) and plain(spot.full) != plain(to.full):
                    raise Refused(400, words.NAME_IS_TAKEN)
                os.replace(spot.full, to.full)
                return
            here = os.stat(spot.name, dir_fd=folder, follow_symlinks=False)
            how = _ONLY_NEW
            try:
                there = os.stat(to.name, dir_fd=other, follow_symlinks=False)
                # The same name in other letters, as in readme.md and README.md.
                if (there.st_dev, there.st_ino) == (here.st_dev, here.st_ino) and plain(spot.full) == plain(to.full):
                    how = 0
            except FileNotFoundError:
                pass
            _rename(folder, spot.name, other, to.name, how)
        except OSError as exc:
            raise refused(exc) from exc


def room_for(folder: str, path: str) -> Spot:
    """Where something new goes, under the name that was asked for. Folders on the way that are not there
    are made."""
    *above, name = parts_of(folder, path) or [""]
    if not name or any(unseen(part) or not part.strip() or "\n" in part or "\t" in part for part in (*above, name)):
        raise Refused(400, words.NAME_DOES_NOT_WORK)
    inside = ""
    for part in above:
        spot = find(folder, os.path.join(inside, part))
        if not os.path.isdir(spot.full):
            make_folder(spot)
        inside = spot.path
    spot = find(folder, os.path.join(inside, name), follows=False)
    return Spot(spot.root, os.path.join(os.path.dirname(spot.path), name))


def put_back(opened: int | None, spot: Spot, *, is_folder: bool, led_to: str | None) -> None:
    """What was deleted, under its name again. A file comes from what is still open of it, a folder has to be
    taken out of the Trash."""
    if os.name == "nt":
        raise Refused(404, words.CANNOT_UNDO)
    with held(spot) as folder, _workshop(folder) as (place, name):
        if opened is None:
            os.symlink(led_to or "", spot.name, dir_fd=folder)
            return
        if is_folder:
            if fcntl is None or not hasattr(fcntl, "F_GETPATH") or not _HAS_RENAMEATX or _libc is None:
                raise Refused(404, words.CANNOT_UNDO)
            now = fcntl.fcntl(opened, fcntl.F_GETPATH, b"\0" * 1024).rstrip(b"\0")
            _checked(_libc.renameatx_np(-2, now, folder, os.fsencode(spot.name), ctypes.c_uint(_ONLY_NEW)))
            return
        cloned = False
        if _HAS_FCLONEFILEAT and _libc is not None:
            try:
                _checked(_libc.fclonefileat(opened, place, os.fsencode(name), 0))
                cloned = True
            except OSError:
                cloned = False
        if not cloned:
            # A volume or platform that cannot clonefile.
            new = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600, dir_fd=place)
            try:
                os.lseek(opened, 0, os.SEEK_SET)
                if _HAS_FCOPYFILE and _libc is not None:
                    _checked(_libc.fcopyfile(opened, new, None, _RIGHTS | _ABOUT | _ATTRIBUTES | _CONTENT))
                else:
                    about = os.fstat(opened)
                    _like(opened, about, new)
                    while chunk := os.read(opened, 1 << 20):
                        left = memoryview(chunk)
                        while left:
                            left = left[os.write(new, left) :]
                    os.fsync(new)
                    os.fchmod(new, stat.S_IMODE(about.st_mode))
            finally:
                os.close(new)
        _rename(place, name, folder, spot.name, _ONLY_NEW)


def clear_workshop() -> None:
    """Takes away what a crash has left behind. Called once, before anything is written."""
    for left in _ours().glob(".hyg-*"):
        left.unlink(missing_ok=True)


@contextmanager
def _opened(folder: int, name: str, *, full_path: str | None = None) -> Iterator[int]:
    """Without `O_NONBLOCK` a named pipe would hold us for ever."""
    try:
        if folder < 0:
            if not full_path or os.path.islink(full_path):
                raise Refused(403, words.FILE_LEADS_OUT)
            file = os.open(full_path, os.O_RDONLY | _O_BINARY)
        else:
            file = os.open(name, os.O_RDONLY | _O_NONBLOCK | _O_NOFOLLOW, dir_fd=folder)
    except OSError as exc:
        raise refused(exc) from exc
    try:
        if is_config_file(file):
            raise Refused(403, words.FILE_NOT_ALLOWED)
        yield file
    finally:
        os.close(file)


def _ours() -> Path:
    return get_db_path().parent / "workshop"


@contextmanager
def _workshop(folder: int) -> Iterator[tuple[int, str]]:
    """A folder and a name for a new version. It is written in a folder of ours when that is on the same
    volume, so that nobody who looks at the project sees half of it. Otherwise next to where it will be."""
    name = f".hyg-{secrets.token_hex(8)}"
    place = -1
    try:
        os.makedirs(_ours(), mode=0o700, exist_ok=True)
        place = os.open(_ours(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        if os.fstat(place).st_dev != os.fstat(folder).st_dev:
            raise OSError(errno.EXDEV, "Another volume")
    except OSError:
        if place >= 0:
            os.close(place)
        place = os.dup(folder)
    try:
        yield place, name
    except OSError as exc:
        raise refused(exc) from exc
    finally:
        try:
            os.unlink(name, dir_fd=place)
        except OSError:
            pass
        os.close(place)


def _like(old: int, about: os.stat_result, new: int) -> None:
    if _HAS_FCOPYFILE and _libc is not None:
        _checked(_libc.fcopyfile(old, new, None, _RIGHTS | _ABOUT))
        # The system keeps a few marks to itself and then says that it failed. The one that makes macOS careful
        # with a file from the internet has to be there.
        if _libc.fcopyfile(old, new, None, _ATTRIBUTES) and _has(old, _QUARANTINE) and not _has(new, _QUARANTINE):
            raise Refused(403, words.FILE_NOT_ALLOWED)
    else:
        if hasattr(os, "fchmod"):
            os.fchmod(new, stat.S_IMODE(about.st_mode))
    # Preserve creation time on platforms exposing st_birthtime (macOS/BSD).
    birthtime = getattr(about, "st_birthtime", None)
    if birthtime is not None:
        os.utime(new, ns=(about.st_atime_ns, int(birthtime * 1e9)))


def _has(file: int, attribute: bytes) -> bool:
    if not _HAS_FGETXATTR or _libc is None:
        return False
    return bool(_libc.fgetxattr(file, attribute, None, 0, 0, 0) >= 0)


def _fill(file: int, data: bytes) -> None:
    left = memoryview(data)
    while left:
        left = left[os.write(file, left) :]
    if fcntl is not None and sys.platform == "darwin":
        try:
            fcntl.fcntl(file, _BARRIER)
        except OSError as exc:
            if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
                raise
            os.fsync(file)
    else:
        os.fsync(file)
    if _all_of(file, len(data)) != data:
        raise OSError(errno.EIO, "Something else is on the disk than what was written")


def _all_of(file: int, most: int) -> bytes:
    os.lseek(file, 0, os.SEEK_SET)
    pieces, left = [], most + 1
    while left > 0 and (piece := os.read(file, min(left, 1 << 20))):
        pieces.append(piece)
        left -= len(piece)
    return b"".join(pieces)


def _swap_in(place: int, name: str, folder: int, target: str, ours: Stamp, expected: Stamp) -> None:
    """The two change places in one step, and then we look at what came out. If that is not what we had read,
    it is newer than what we know, and goes back in."""
    if stamp(os.stat(target, dir_fd=folder, follow_symlinks=False)) != expected:
        raise Changed
    try:
        _rename(place, name, folder, target, _SWAP)
    except OSError as exc:
        if exc.errno not in (errno.ENOTSUP, errno.EINVAL):
            raise
        # A volume that cannot do that, such as a server or a stick.
        os.replace(name, target, src_dir_fd=place, dst_dir_fd=folder)
        return
    inside, out = ours, stamp(os.stat(name, dir_fd=place, follow_symlinks=False))
    if out == expected:
        return
    while True:
        try:
            _rename(place, name, folder, target, _SWAP)
        except FileNotFoundError:
            # In this moment it was deleted, which was meant for what came out.
            _rename(place, name, folder, target, _ONLY_NEW)
            raise Changed from None
        came = stamp(os.stat(name, dir_fd=place, follow_symlinks=False))
        if came == inside:
            raise Changed
        # Even in this moment somebody wrote again. That is the newest one now.
        inside, out = out, came


def _rename(folder: int, name: str, to_folder: int, to: str, how: int) -> None:
    if _HAS_RENAMEATX and _libc is not None:
        _checked(_libc.renameatx_np(folder, os.fsencode(name), to_folder, os.fsencode(to), ctypes.c_uint(how)))
        return
    if how == _SWAP:
        raise OSError(errno.ENOTSUP, "RENAME_SWAP unsupported on this platform")
    if how == _ONLY_NEW:
        try:
            os.stat(to, dir_fd=to_folder, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise OSError(errno.EEXIST, os.strerror(errno.EEXIST))
    os.replace(name, to, src_dir_fd=folder, dst_dir_fd=to_folder)


def _checked(result: int) -> None:
    if result:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
