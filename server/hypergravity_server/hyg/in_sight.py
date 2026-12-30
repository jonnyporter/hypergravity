"""Whether a person sees this console of Windows.

An agent, a service or a planned task gives its programs a console, too, one that nobody sees. A question asked there would get its
answer from the agent and not from the person. So a console only counts when it is certain that it is in front of somebody:

- It has a window of its own, open on the desktop of the person.
- It has none, as in Windows Terminal and in editors, but the program that shows it is a known terminal with an open window. Where the
  chain of parents ends says nothing about that: an agent that somebody started in Windows Terminal opens consoles of its own, unseen.

In doubt there is nobody. A window of Git Bash is such a case, since Windows does not know which program its shell came from.
"""

from __future__ import annotations

import ctypes
import os
from collections.abc import Iterable, Iterator
from functools import cache
from typing import Any

_OWN_WINDOW, _LENT_WINDOW = "ConsoleWindowClass", "PseudoConsoleWindow"
_ROOT_OWNER, _NAME, _CONSOLE_HOST = 3, 2, 49
_DESKTOP = ("WinSta0", "Default")

TERMINALS = frozenset(f"{name}.exe" for name in (
    "windowsterminal", "alacritty", "hyper", "rio", "tabby", "warp", "wezterm-gui",
    "code", "code - insiders", "cursor", "vscodium", "windsurf", "zed",
    "clion64", "datagrip64", "goland64", "idea64", "phpstorm64", "pycharm64", "rider64", "rubymine64", "rustrover64", "studio64",
    "webstorm64",
))  # fmt: skip


@cache
def is_a_persons() -> bool:
    """Asked once: whoever puts the window away while something runs is still the one who started it."""
    try:
        return _is_a_persons()
    except (OSError, AttributeError):
        return False


def _is_a_persons() -> bool:
    system = _System()
    window = system.console()
    if not window or not system.is_on_the_desktop():
        return False
    kind = system.kind(window)
    if kind == _OWN_WINDOW:
        return system.is_open(window)
    if kind != _LENT_WINDOW:
        return False
    owner = system.owner(window)
    if owner != window and system.is_open(owner):
        return system.program(system.pid(owner)) in TERMINALS
    return is_from_a_terminal(system.makers(), system.with_open_windows())


def is_from_a_terminal(makers: Iterable[tuple[int, str]], with_open_windows: set[int]) -> bool:
    """`makers` begins with the program that has made the console. An editor does it in one part of it, and another has the window."""
    first = None
    for pid, name in makers:
        first = first or name
        if name != first or name not in TERMINALS:
            return False
        if pid in with_open_windows:
            return True
    return False


class _System:
    """What Windows says about it."""

    def __init__(self) -> None:
        self._user: Any = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
        self._kernel: Any = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
        handle, number = ctypes.c_void_p, ctypes.c_uint
        for call in (
            self._kernel.GetConsoleWindow, self._kernel.GetCurrentProcess,
            self._user.GetAncestor, self._user.GetThreadDesktop, self._user.GetProcessWindowStation,
        ):  # fmt: skip
            call.restype = handle
        self._user.IsWindowVisible.argtypes = self._user.IsIconic.argtypes = (handle,)
        self._user.GetAncestor.argtypes = (handle, number)
        self._user.GetClassNameW.argtypes = (handle, ctypes.c_wchar_p, ctypes.c_int)
        self._user.GetWindowThreadProcessId.argtypes = (handle, ctypes.POINTER(number))
        self._user.GetUserObjectInformationW.argtypes = (handle, ctypes.c_int, handle, number, handle)

    def console(self) -> int | None:
        return self._kernel.GetConsoleWindow()

    def is_on_the_desktop(self) -> bool:
        """Services live in a session without a person, and some programs keep a desktop that is never shown."""
        session = ctypes.c_uint()
        if not self._kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) or not session.value:
            return False
        places = self._user.GetProcessWindowStation(), self._user.GetThreadDesktop(self._kernel.GetCurrentThreadId())
        return tuple(map(self._name, places)) == _DESKTOP

    def _name(self, place: int | None) -> str:
        name = ctypes.create_unicode_buffer(256)
        good = self._user.GetUserObjectInformationW(place, _NAME, name, ctypes.sizeof(name), None)
        return name.value if good else ""

    def kind(self, window: int) -> str:
        name = ctypes.create_unicode_buffer(256)
        self._user.GetClassNameW(window, name, len(name))
        return name.value

    def is_open(self, window: int | None) -> bool:
        return bool(window and self._user.IsWindowVisible(window) and not self._user.IsIconic(window))

    def owner(self, window: int) -> int | None:
        return self._user.GetAncestor(window, _ROOT_OWNER)

    def pid(self, window: int | None) -> int:
        pid = ctypes.c_uint()
        self._user.GetWindowThreadProcessId(window, ctypes.byref(pid))
        return pid.value

    def program(self, pid: int) -> str:
        from ..platform.win_callers import query_pid_image_path

        return os.path.basename(query_pid_image_path(pid) or "").lower()

    def makers(self) -> Iterator[tuple[int, str]]:
        """Who has started the program that keeps this console, and who has started that one, as far as it is certain."""
        from ..platform.win_callers import query_pid_creation_time, snapshot_parent_pids

        host = ctypes.c_size_t()
        ask = ctypes.WinDLL("ntdll").NtQueryInformationProcess  # type: ignore[attr-defined]
        ask.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p)
        if ask(self._kernel.GetCurrentProcess(), _CONSOLE_HOST, ctypes.byref(host), ctypes.sizeof(host), None):
            return
        parents, pid = snapshot_parent_pids(), host.value & ~3
        began = query_pid_creation_time(pid)
        while began and (above := parents.get(pid)):
            # The number of a parent that has gone may belong to a younger program by now.
            earlier = query_pid_creation_time(above)
            if not earlier or earlier > began:
                return
            yield above, self.program(above)
            pid, began = above, earlier

    def with_open_windows(self) -> set[int]:
        found: set[int] = set()

        def look(window: int, _: int) -> bool:
            if self.is_open(window):
                found.add(self.pid(window))
            return True

        kind = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)  # type: ignore[attr-defined]
        self._user.EnumWindows(kind(look), None)
        return found
