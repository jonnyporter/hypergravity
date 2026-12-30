"""What the tests take for granted on macOS, as Windows has it.

A home folder that a test sets counts for everything, and links to folders become junctions, which everybody may make. A
link to a file needs rights that most accounts do not have. Where a test cannot set up the link it is about, it is left out.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.platform import names

_NOT_ALLOWED = 1314
_TESTS = str(Path(__file__).resolve().parent.parent)


def prepare() -> None:
    # The tests know every sentence as the Mac says it. `test_platform_names.py` has the names of the other systems.
    names._NAMES = {}
    _follow_home()
    _link_with_junctions()
    _write_lines_as_given()
    _wait_as_long_as_said()


def _follow_home() -> None:
    set_one = pytest.MonkeyPatch.setenv

    def setenv(self: pytest.MonkeyPatch, name: str, value: Any, prepend: str | None = None) -> None:
        set_one(self, name, value if isinstance(value, str) else str(value), prepend)
        if name == "HOME":
            set_one(self, "USERPROFILE", str(value))

    pytest.MonkeyPatch.setenv = setenv  # type: ignore[method-assign]


def _asked_by_a_test(depth: int) -> bool:
    asks = sys._getframe(depth + 1).f_code.co_filename
    return os.path.realpath(asks).startswith(_TESTS)


def _write_lines_as_given() -> None:
    """A test says which bytes a file has. What the helper itself writes stays as it is, with every mistake."""
    write = Path.write_text

    def write_text(self: Path, data: str, encoding: str | None = None, errors: str | None = None, newline: str | None = None) -> int:
        if _asked_by_a_test(1):
            encoding, newline = encoding or "utf-8", newline or "\n"
        return write(self, data, encoding, errors, newline)

    Path.write_text = write_text  # type: ignore[method-assign]


def _wait_as_long_as_said() -> None:
    """The clock of the loop goes in steps of 16 ms there, so 500 times `sleep(0.01)` would be over in one second and not in five."""

    class Loop(asyncio.ProactorEventLoop):  # type: ignore[name-defined, misc]
        def __init__(self) -> None:
            super().__init__()
            self._clock_resolution = 0.0001

        def time(self) -> float:
            return time.perf_counter()

    asyncio.WindowsProactorEventLoopPolicy._loop_factory = Loop  # type: ignore[attr-defined]


def _link_with_junctions() -> None:
    import _winapi

    link = os.symlink

    def symlink(src: Any, dst: Any, target_is_directory: bool = False, *, dir_fd: int | None = None) -> None:
        try:
            link(src, dst, target_is_directory, dir_fd=dir_fd)
            return
        except OSError as exc:
            asks = sys._getframe(1).f_code.co_filename
            if asks.endswith("pathlib.py"):
                asks = sys._getframe(2).f_code.co_filename
            # What the helper itself does with this answer is part of the test.
            if getattr(exc, "winerror", None) != _NOT_ALLOWED or not os.path.realpath(asks).startswith(_TESTS):
                raise
        leads_to = Path(os.fspath(dst)).absolute().parent / os.fspath(src)
        if not leads_to.is_dir():
            pytest.skip("Only an administrator may link to a file on Windows")
        _winapi.CreateJunction(str(leads_to.resolve()), os.fspath(dst))

    os.symlink = symlink
