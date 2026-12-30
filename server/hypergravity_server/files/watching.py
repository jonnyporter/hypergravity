"""Hears at once when one of some files is written, replaced, moved or deleted.

Most programs do not write into a file, they put a new one in its place. So the name counts and not the
file: its folder is watched too, and when that is not there, the next one above it. The system tells us.
Nothing is looked at again and again, and without open files nothing happens at all.
"""

from __future__ import annotations

import asyncio
import os
import select
from collections.abc import Callable, Iterable
from contextlib import suppress
from typing import Any

from .. import platform
from ..platform import at

if not platform.IS_WINDOWS:
    import fcntl
else:
    fcntl = None  # type: ignore[assignment]

_HAS_KQUEUE = hasattr(select, "kqueue") and hasattr(select, "KQ_NOTE_WRITE")
_WHAT = (
    (
        select.KQ_NOTE_WRITE
        | select.KQ_NOTE_EXTEND
        | select.KQ_NOTE_DELETE
        | select.KQ_NOTE_RENAME
        | select.KQ_NOTE_ATTRIB
        | select.KQ_NOTE_REVOKE
    )
    if _HAS_KQUEUE
    else 0
)
_EVENTS_AT_ONCE = 256
_POLL_INTERVAL = 0.1


def _stat_sig(path: str) -> tuple[int, int, int] | None:
    try:
        st = os.stat(path, follow_symlinks=False)
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None


class Watcher:
    def __init__(self, heard: Callable[[str], None]) -> None:
        self._heard = heard
        self._queue: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        # Each file with the folder that is watched for it, and what is open for the two.
        self._files: dict[str, str] = {}
        self._opened: dict[str, int] = {}
        self._paths: dict[int, str] = {}
        # Fallback mtime snapshots when kqueue is unavailable (Windows / Linux).
        self._snapshots: dict[str, tuple[int, int, int] | None] = {}
        self._numbers: dict[str, int] = {}
        self._poll_task: asyncio.Task[None] | None = None

    def set(self, files: Iterable[str]) -> None:
        """These from now on, and no others."""
        wanted = set(files)
        if not _HAS_KQUEUE:
            for gone in self._files.keys() - wanted:
                del self._files[gone]
                self._snapshots.pop(gone, None)
                self._numbers.pop(gone, None)
            for file in wanted - self._files.keys():
                self._files[file] = os.path.dirname(file)
                self._look(file)
            if not self._files:
                self.close()
            elif self._poll_task is None or self._poll_task.done():
                with suppress(RuntimeError):
                    self._poll_task = asyncio.get_running_loop().create_task(self._poll_loop())
            return
        for gone in self._files.keys() - wanted:
            del self._files[gone]
        for file in wanted - self._files.keys():
            self._files[file] = ""
            self._arm(file)
        self._let_go()
        if not self._files:
            self.close()

    async def _poll_loop(self) -> None:
        try:
            while self._files:
                await asyncio.sleep(_POLL_INTERVAL)
                for file in await asyncio.to_thread(self._changed, list(self._files)):
                    if file in self._files:
                        self._look(file)
                        self._heard(file)
        except asyncio.CancelledError:
            pass

    def _changed(self, files: list[str]) -> list[str]:
        before = dict(self._snapshots)
        return [file for file in files if file in before and _stat_sig(file) != before[file]]

    def _look(self, file: str) -> None:
        sig = self._snapshots[file] = _stat_sig(file)
        # The number of what is gone still tells where it went.
        if sig is not None:
            self._numbers[file] = sig[2]

    def _arm(self, file: str) -> None:
        """Once more after each change, because there can be another file under this name now."""
        folder = os.path.dirname(file)
        while not os.path.isdir(folder) and folder != os.path.dirname(folder):
            folder = os.path.dirname(folder)
        self._files[file] = folder
        self._open(folder)
        self._open(file)
        self._let_go()

    def where(self, file: str) -> str | None:
        """Where the file is now that had this name before."""
        if not _HAS_KQUEUE or fcntl is None:
            if os.path.lexists(file):
                return file
            number = self._numbers.get(file)
            return at.with_number(os.path.dirname(file), number) if number else None
        opened = self._opened.get(file)
        try:
            if opened is None or not os.fstat(opened).st_nlink or fcntl is None or not hasattr(fcntl, "F_GETPATH"):
                return None
            return os.fsdecode(fcntl.fcntl(opened, fcntl.F_GETPATH, b"\0" * 1024).rstrip(b"\0"))
        except OSError:
            return None

    def close(self) -> None:
        self._files.clear()
        self._snapshots.clear()
        self._numbers.clear()
        if self._poll_task is not None:
            self._poll_task.cancel()
            self._poll_task = None
        self._let_go()
        if self._queue is not None and self._loop is not None:
            self._loop.remove_reader(self._queue.fileno())
            self._queue.close()
        self._queue = self._loop = None

    def _open(self, path: str) -> None:
        opened = self._opened.get(path)
        if opened is not None:
            try:
                there, ours = os.stat(path, follow_symlinks=False), os.fstat(opened)
            except OSError:
                # Nothing has this name now. What had it stays open, because it knows where it went.
                return
            if (there.st_dev, there.st_ino) == (ours.st_dev, ours.st_ino):
                return
            self._close(path)
        try:
            new = os.open(
                path,
                getattr(os, "O_EVTONLY", os.O_RDONLY)
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0),
            )
        except OSError:
            return
        if self._queue is None:
            self._queue, self._loop = select.kqueue(), asyncio.get_running_loop()
            self._loop.add_reader(self._queue.fileno(), self._listen)
        listen = select.kevent(new, select.KQ_FILTER_VNODE, select.KQ_EV_ADD | select.KQ_EV_CLEAR, _WHAT)
        try:
            self._queue.control([listen], 0)
        except OSError:
            # Something that cannot be watched, for example on some servers.
            os.close(new)
            return
        self._opened[path], self._paths[new] = new, path

    def _close(self, path: str) -> None:
        opened = self._opened.pop(path)
        del self._paths[opened]
        os.close(opened)

    def _let_go(self) -> None:
        needed = self._files.keys() | set(self._files.values())
        for path in [path for path in self._opened if path not in needed]:
            self._close(path)

    def _listen(self) -> None:
        if self._queue is None:
            return
        paths = {self._paths.get(int(event.ident)) for event in self._queue.control(None, _EVENTS_AT_ONCE, 0)}
        for file, folder in list(self._files.items()):
            if file in paths or folder in paths:
                self._arm(file)
                self._heard(file)
