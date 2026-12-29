"""What only macOS itself can do with files, asked through its own libraries."""

from __future__ import annotations

import ctypes
import mmap
import os
import shutil
import sys
from ctypes import POINTER, byref, c_bool, c_char_p, c_int, c_longlong, c_size_t, c_void_p
from pathlib import Path
from typing import Any

_FOUNDATION = "/System/Library/Frameworks/Foundation.framework/Foundation"


class _Foundation:
    """A few calls of the Objective-C library. Everything it makes goes when the block ends."""

    def __init__(self) -> None:
        ctypes.CDLL(_FOUNDATION)
        self.lib = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        for name in ("objc_getClass", "sel_registerName", "objc_autoreleasePoolPush"):
            getattr(self.lib, name).restype = c_void_p
        self.lib.objc_getClass.argtypes = self.lib.sel_registerName.argtypes = [c_char_p]
        self.lib.objc_autoreleasePoolPop.argtypes = [c_void_p]

    def __enter__(self) -> _Foundation:
        self.pool = self.lib.objc_autoreleasePoolPush()
        return self

    def __exit__(self, *_: object) -> None:
        self.lib.objc_autoreleasePoolPop(self.pool)

    def send(self, to: Any, name: str, *args: Any, takes: tuple[Any, ...] = (), gives: Any = c_void_p) -> Any:
        if isinstance(to, str):
            to = self.lib.objc_getClass(to.encode())
        kind = ctypes.CFUNCTYPE(gives, c_void_p, c_void_p, *takes)
        return kind(("objc_msgSend", self.lib))(to, self.lib.sel_registerName(name.encode()), *args)

    def text(self, value: str) -> Any:
        return self.send("NSString", "stringWithUTF8String:", value.encode(), takes=(c_char_p,))

    def url(self, path: Path) -> Any:
        return self.send("NSURL", "fileURLWithPath:", self.text(str(path)), takes=(c_void_p,))


def move_to_trash(path: Path) -> bool:
    """As the Finder does it on macOS, or removes the item directly on other platforms."""
    if sys.platform != "darwin":
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            return True
        except OSError:
            return False
    with _Foundation() as mac:
        files = mac.send("NSFileManager", "defaultManager")
        return bool(mac.send(
            files, "trashItemAtURL:resultingItemURL:error:", mac.url(path), None, None,
            takes=(c_void_p, c_void_p, c_void_p), gives=c_bool,
        ))


def free_on_disk(path: Path) -> int:
    """Bytes that macOS gives for something a person asked for. It counts what it can clear away
    itself, as the Finder does. `path` need not exist yet."""
    while not path.exists() and path != path.parent:
        path = path.parent
    free = shutil.disk_usage(path).free
    if sys.platform != "darwin":
        return free
    try:
        with _Foundation() as mac:
            value = c_void_p()
            key = mac.text("NSURLVolumeAvailableCapacityForImportantUsageKey")
            if mac.send(
                mac.url(path), "getResourceValue:forKey:error:", byref(value), key, None,
                takes=(POINTER(c_void_p), c_void_p, c_void_p), gives=c_bool,
            ) and value:
                # Only volumes that macOS looks after itself have it.
                free = max(free, int(mac.send(value, "longLongValue", gives=c_longlong)))
    except (OSError, AttributeError):
        pass
    return free


# At so many places of a file it is looked whether they are in memory.
_LOOKS = 1000
_FAILED = 2**64 - 1


def in_memory(file: Path) -> int:
    """About how many bytes of a file are in memory, whoever has read them."""
    size, seen = look_at(file)
    return size * sum(seen) // max(1, len(seen))


def look_at(file: Path) -> tuple[int, bytes]:
    """The size of a file, and for many places in it, always the same ones, 1 when they are in memory
    and 0 when they are not. That takes no longer for a large file, and reads nothing from the disk."""
    if os.name == "nt" or not hasattr(mmap, "PROT_READ"):
        try:
            return os.stat(file).st_size, b""
        except OSError:
            return 0, b""
    lib = ctypes.CDLL(None)
    lib.mmap.restype = c_void_p
    lib.mmap.argtypes = [c_void_p, c_size_t, c_int, c_int, c_int, c_longlong]
    lib.munmap.argtypes = [c_void_p, c_size_t]
    lib.mincore.argtypes = [c_void_p, c_size_t, c_char_p]
    with open(file, "rb") as there:
        size = os.fstat(there.fileno()).st_size
        start = lib.mmap(None, size, mmap.PROT_READ, mmap.MAP_SHARED, there.fileno(), 0) if size else None
    if start in (None, _FAILED):
        return size, b""
    pages, says, seen = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE, ctypes.create_string_buffer(1), bytearray()
    looks = min(_LOOKS, pages)
    for look in range(looks):
        page = look * pages // looks
        is_there = lib.mincore(start + page * mmap.PAGESIZE, 1, says) == 0 and says.raw[0] & 1
        seen.append(1 if is_there else 0)
    lib.munmap(start, size)
    return size, bytes(seen)


def is_beside(path: Path, other: Path) -> bool:
    """Whether both are on the same volume."""
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        return os.stat(path).st_dev == os.stat(other).st_dev
    except OSError:
        return False
