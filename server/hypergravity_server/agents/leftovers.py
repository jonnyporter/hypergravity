"""Bridge files left in the temporary folder by a helper that ended hard."""

from __future__ import annotations

import os
import re
import stat
import tempfile
import time

# Old names had no process id, so they are only removed once they cannot belong to a live turn.
_OLD_AFTER_SECONDS = 24 * 60 * 60
_WITH_PID = re.compile(r"hypergravity-([1-9][0-9]*)-[A-Za-z0-9_]+\.json")
_OLD_NAME = re.compile(r"hypergravity-[A-Za-z0-9_]+\.json")


def remove_leftovers(folder: str | os.PathLike[str] | None = None) -> int:
    """Remove stale bridge config files from the temporary folder. Returns how many went."""
    if not hasattr(os, "getuid"):
        return 0
    uid = os.getuid()
    now = time.time()
    removed = 0
    try:
        target = os.fspath(folder) if folder is not None else tempfile.gettempdir()
        with os.scandir(target) as entries:
            for entry in entries:
                if _should_remove(entry, uid=uid, now=now):
                    try:
                        os.unlink(entry.path)
                        removed += 1
                    except OSError:
                        continue
    except OSError:
        return removed
    return removed


def _should_remove(entry: os.DirEntry[str], *, uid: int, now: float) -> bool:
    if match := _WITH_PID.fullmatch(entry.name):
        pid: int | None = int(match[1])
    elif _OLD_NAME.fullmatch(entry.name):
        pid = None
    else:
        return False

    try:
        info = entry.stat(follow_symlinks=False)
    except OSError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
        return False
    if pid is not None:
        return not _is_running(pid)
    return now - info.st_mtime > _OLD_AFTER_SECONDS


def _is_running(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Another user's process has this id now, so leave the file alone.
        return True
    except (OSError, OverflowError):
        return True
    return True
