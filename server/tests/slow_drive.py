"""A folder that stands in for a drive outside of this Mac, and that can hang."""

from __future__ import annotations

import builtins
import os
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.localmodels import drives


class Drive:
    """While it hangs, whoever asks it for something waits."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.volume, self.waiting = folder, b"first", 0
        self._answers = threading.Event()
        self._answers.set()

    def hang(self) -> None:
        self._answers.clear()

    def answer(self) -> None:
        """Those who were left behind come back, and end."""
        self._answers.set()
        for thread in threading.enumerate():
            if thread.name == "asks a drive" and thread is not threading.current_thread():
                thread.join(10)

    def has(self, path: Any) -> bool:
        return isinstance(path, str | os.PathLike) and Path(path).is_relative_to(self.folder)

    def wait(self) -> None:
        if not self._answers.is_set():
            self.waiting += 1
            self._answers.wait(60)
            self.waiting -= 1

    def held(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def ask(path: Any, *more: Any, **named: Any) -> Any:
            if self.has(path):
                self.wait()
            return real(path, *more, **named)

        return ask


def slow(patch: pytest.MonkeyPatch, folder: Path) -> Drive:
    """Makes this folder a drive, as long as the patches hold."""
    drive = Drive(folder)
    for name in ("stat", "lstat", "scandir", "listdir", "open"):
        patch.setattr(os, name, drive.held(getattr(os, name)))
    if os.name == "nt":  # There these ask the disk themselves, without `stat`.
        for name in ("exists", "isfile", "isdir"):
            patch.setattr(os.path, name, drive.held(getattr(os.path, name)))
    patch.setattr(builtins, "open", drive.held(builtins.open))
    patch.setattr(drives, "name_of", lambda path: "Slow" if drive.has(path) else "")
    patch.setattr(drives, "connected", lambda: {"slow": drive.volume})
    patch.setattr(drives, "PATIENCE", 0.3)
    return drive


@pytest.fixture
def hold(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[Path], Drive]]:
    made: list[Drive] = []

    def build(folder: Path) -> Drive:
        made.append(slow(monkeypatch, folder))
        return made[-1]

    yield build
    for drive in made:
        drive.answer()
    drives._silent.clear()
