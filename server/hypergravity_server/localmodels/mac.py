"""What only macOS itself can do with files, asked through its own libraries."""

from __future__ import annotations

import ctypes
import os
import shutil
from ctypes import POINTER, byref, c_bool, c_char_p, c_longlong, c_void_p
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
    """As the Finder does it, so that it can be put back."""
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


def is_beside(path: Path, other: Path) -> bool:
    """Whether both are on the same volume."""
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        return os.stat(path).st_dev == os.stat(other).st_dev
    except OSError:
        return False
