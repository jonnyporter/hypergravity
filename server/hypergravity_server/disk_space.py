"""Disk failures can affect SQLite readers as well as writers."""

from __future__ import annotations

import errno
import shutil
import sqlite3
from pathlib import Path

from .config import get_db_path

MIN_FREE = 200_000_000


def free_bytes(path: Path | None = None) -> int | None:
    try:
        return shutil.disk_usage((path or get_db_path()).parent).free
    except OSError:
        return None


def require_room(path: Path) -> None:
    free = free_bytes(path)
    if free is not None and free < MIN_FREE:
        raise OSError(errno.ENOSPC, "Not enough disk space")


def is_disk_full_error(exc: BaseException, path: Path | None = None) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if getattr(current, "status", None) == 507:
            return True
        if isinstance(current, OSError):
            if current.errno in (errno.ENOSPC, errno.EDQUOT) or "no space left" in str(current).lower():
                return True
        if isinstance(current, sqlite3.Error):
            text = str(current).lower()
            code = getattr(current, "sqlite_errorcode", None)
            if code == sqlite3.SQLITE_FULL or any(s in text for s in ("disk full", "disk is full", "no space left")):
                return True
            if "disk i/o error" in text or (code is not None and code & 255 == sqlite3.SQLITE_IOERR):
                free = free_bytes(path)
                if free is not None and free < MIN_FREE:
                    return True
        current = current.__cause__ or current.__context__
    return False
