"""Which program on this Mac is calling.

The token of this Mac stands in a file that every program of the person can read, also one that an
agent has started. With the token alone such a program could say yes to its own questions, or let in a
phone. So the helper also looks who holds the other end of the connection. What it has started itself,
and everything that was started from there, is sent away.

This does not stop a program that lets somebody else work for it, such as Terminal, launchd or a proxy.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import socket
import struct
import sys
from contextlib import suppress

from typing import Any

from . import platform

logger = logging.getLogger("hypergravity.callers")

# words: draft. Both are read in Terminal, or by an agent. The first when an agent, or a command of one,
# has started `hyg`. The second when macOS doesn't show us the program, as with `sudo hyg`.
FROM_AN_AGENT = "An agent started this program, so it can\u2019t use Hypergravity."
UNKNOWN = "Hypergravity can\u2019t tell which program this is. Try again without sudo."
if sys.platform == "win32":
    UNKNOWN = "Hypergravity can\u2019t tell which program this is. Try again without running it as administrator."

LAUNCHD = 1
# From <sys/proc_info.h>: what to ask for, and where the few things that count here stand in the answer.
_OPEN_FILES, _IN_SHORT, _COALITION, _SOCKET = 1, 13, 20, 3
_IS_SOCKET, _IS_TCP = 2, 2
_KIND_AT, _THEIR_PORT_AT, _OWN_PORT_AT, _THEIR_ADDRESS_AT, _OWN_ADDRESS_AT, _END = 256, 264, 268, 308, 324, 328
_HERE = "127.0.0.1"
_KEPT = 8


class _Mac:
    """The few questions, asked with libproc. Nothing comes for a program that has gone."""

    def __init__(self) -> None:
        self._library = ctypes.CDLL("/usr/lib/libproc.dylib")

    def _ask(self, pid: int, what: int, size: int) -> bytes:
        data = ctypes.create_string_buffer(size)
        got = self._library.proc_pidinfo(pid, what, ctypes.c_uint64(0), data, size)
        return data.raw[: max(got, 0)]

    def programs(self) -> list[int]:
        """As macOS keeps them, the newest first."""
        room = max(self._library.proc_listallpids(None, 0), 0) + 256
        found = (ctypes.c_int * room)()
        return found[: max(self._library.proc_listallpids(found, ctypes.sizeof(found)), 0)]

    def parent(self, pid: int) -> int | None:
        """Also of a program of somebody else: between Terminal and the shell is `login`, which is root's."""
        told = self._ask(pid, _IN_SHORT, 64)
        return struct.unpack_from("<I", told, 4)[0] if len(told) == 64 else None

    def coalition(self, pid: int) -> int | None:
        """macOS keeps an app and all that comes from it together, also what has left its parent."""
        told = self._ask(pid, _COALITION, 40)
        return struct.unpack_from("<Q", told)[0] if len(told) == 40 else None

    def holds(self, pid: int, own: int, theirs: int) -> bool:
        """Whether it has a connection from the port `own` to the port `theirs`, both on 127.0.0.1. The same two
        numbers can be in use between other addresses at the same time, by somebody else."""
        here = socket.inet_aton(_HERE)
        wanted = {
            _THEIR_PORT_AT: struct.pack(">H", theirs), _OWN_PORT_AT: struct.pack(">H", own),
            _THEIR_ADDRESS_AT: here, _OWN_ADDRESS_AT: here,
        }
        about = ctypes.create_string_buffer(1024)
        for number, kind in struct.iter_unpack("<iI", self._ask(pid, _OPEN_FILES, 8 * 10_240)):
            if kind != _IS_SOCKET or self._library.proc_pidfdinfo(pid, number, _SOCKET, about, 1024) < _END:
                continue
            told = about.raw
            if struct.unpack_from("<I", told, _KIND_AT)[0] == _IS_TCP and all(
                told.startswith(value, place) for place, value in wanted.items()
            ):
                return True
        return False


class _Linux:
    """The same questions, answered by the files that Linux has about every program."""

    def __init__(self, about: str = "/proc") -> None:
        self._about = about
        os.stat(f"{about}/self/stat")

    def _read(self, place: str) -> str:
        with suppress(OSError), open(f"{self._about}/{place}", encoding="utf-8", errors="replace") as file:
            return file.read()
        return ""

    def programs(self) -> list[int]:
        return sorted((int(name) for name in os.listdir(self._about) if name.isdecimal()), reverse=True)

    def parent(self, pid: int) -> int | None:
        # The name of a program stands in brackets before it, and can have spaces and brackets of its own.
        told = self._read(f"{pid}/stat").rpartition(")")[2].split()
        return int(told[1]) if len(told) > 1 else None

    def coalition(self, pid: int) -> str | None:
        """The desktop starts every app in a control group of its own, and what comes from the app stays in there."""
        return self._read(f"{pid}/cgroup") or None

    def is_apart(self, pid: int) -> bool:
        """Whether the group is there for this program, and not for the terminal that it was started in."""
        parent = self.parent(pid)
        own, above = self.coalition(pid), self.coalition(parent) if parent else None
        return own is not None and above is not None and own != above

    def socket(self, own: int, theirs: int) -> str | None:
        """The number of the open connection between these two ports, both on 127.0.0.1."""
        here = struct.unpack("=I", socket.inet_aton(_HERE))[0]
        # A program that speaks IPv6 can call 127.0.0.1 too, and stands in the other list then.
        mapped = "0000000000000000" + "".join(f"{struct.unpack('=I', part)[0]:08X}" for part in (b"\0\0\xff\xff", socket.inet_aton(_HERE)))
        for name, address in (("tcp", f"{here:08X}"), ("tcp6", mapped)):
            wanted = [f"{address}:{own:04X}", f"{address}:{theirs:04X}", "01"]
            for line in self._read(f"self/net/{name}").splitlines()[1:]:
                told = line.split()
                if told[1:4] == wanted and len(told) > 9:
                    return told[9]
        return None

    def holds(self, pid: int, own: int, theirs: int) -> bool:
        number = self.socket(own, theirs)
        return number is not None and self.has(pid, number)

    def has(self, pid: int, number: str) -> bool:
        folder = f"{self._about}/{pid}/fd"
        with suppress(OSError):  # It has gone, or belongs to somebody else.
            for name in os.listdir(folder):
                with suppress(OSError):
                    if os.readlink(f"{folder}/{name}") == f"socket:[{number}]":
                        return True
        return False


class Callers:
    def __init__(self, port: int, *, started_by_app: bool, supervisor_pid: int | None = None) -> None:
        self._port = port
        self._is_windows = sys.platform == "win32"
        self._started_by_app = started_by_app
        if self._is_windows:
            from .platform.win_callers import resolve_supervisor_pid

            resolved_sup = resolve_supervisor_pid(supervisor_pid) if started_by_app else None
            supervisor = platform.ProcessIdentity(resolved_sup) if resolved_sup is not None else None
            self._win: Any = platform.WindowsCallers(
                port=port,
                supervisor=supervisor,
                from_agent_message=FROM_AN_AGENT,
                unknown_message=UNKNOWN,
            )
            self._mac: Any = self._win
            self._app: int | None = supervisor.pid if supervisor is not None else None
            self._coalition: int | str | None = None
        elif sys.platform == "linux":
            self._win = None
            self._mac = _Linux()
            self._app = (supervisor_pid or os.getppid()) if started_by_app else None
            is_apart = self._app is not None and self._mac.is_apart(self._app)
            self._coalition = self._mac.coalition(os.getpid()) if is_apart else None
        else:
            self._win = None
            self._mac = _Mac()
            self._app = os.getppid() if started_by_app else None
            # When macOS has started the app, everything in this coalition comes from the app or from this helper.
            # Started in Terminal, both are in the one of Terminal, with the person's own programs.
            is_apart = self._app is not None and self._mac.parent(self._app) == LAUNCHD
            self._coalition = self._mac.coalition(os.getpid()) if is_apart else None
        self._has_seen_app = False
        # Who was let in is looked at first. It is only faster, nobody is trusted because of it.
        self._known: list[int] = []

    @classmethod
    def when_possible(
        cls,
        port: int,
        *,
        started_by_app: bool,
        supervisor_pid: int | None = None,
    ) -> Callers | None:
        """Nothing, and a line in the log, on an OS that answers in another way.

        On Windows, verifies live `GetExtendedTcpTable` ownership of an ESTABLISHED loopback
        socket and (when `started_by_app=True`) retains the supervisor's `ProcessIdentity`.
        """
        with suppress(OSError, AttributeError, struct.error):
            with socket.create_server((_HERE, 0)) as server:
                there = server.getsockname()[1]
                with socket.create_connection((_HERE, there)) as here:
                    callers, me = (
                        cls(port, started_by_app=started_by_app, supervisor_pid=supervisor_pid),
                        os.getpid(),
                    )
                    if callers._is_windows:
                        assert callers._win is not None
                        if callers._win.holds(me, here.getsockname()[1], there):
                            if not started_by_app or (
                                callers._win.supervisor is not None
                                and callers._win.supervisor.is_alive()
                                and callers._win.supervisor.creation_time_matches()
                            ):
                                return callers
                    elif callers._mac.holds(me, here.getsockname()[1], there) and callers._mac.coalition(me):
                        return callers
        if sys.platform in ("darwin", "win32", "linux"):
            logger.warning("The system doesn't tell which program is calling")
        return None

    def is_app(self, host: str, port: int) -> bool:
        """Only the app that launched this helper. No fallback for an unknown caller."""
        if self._is_windows:
            assert self._win is not None
            return bool(self._win.is_app(host, port))
        return host == _HERE and self._app is not None and self._mac.holds(self._app, port, self._port)

    async def problem(self, host: str, port: int) -> str | None:
        """Why the program that calls from there is sent away. `None` for one that the person uses."""
        if self._is_windows:
            assert self._win is not None
            # Fail closed on Windows: never apply the macOS pre-first-request unknown fallback.
            return await self._win.problem(host, port)
        if host != _HERE:
            return UNKNOWN  # A program may also call from the address this machine has in the network.
        if self.is_app(host, port):
            self._has_seen_app = True
            return None
        found = await asyncio.to_thread(self._look, port)
        if found == UNKNOWN and self._app is not None and not self._has_seen_app:
            # This may be a macOS that hides the connections of the app. An app that is kept away from its
            # own helper would be worse than a program that nobody recognizes.
            return None
        return found

    def _look(self, port: int) -> str | None:
        if self._is_windows:
            assert self._win is not None
            return self._win._check(port)
        everybody = (*self._known, *self._mac.programs())
        if sys.platform == "linux":
            number = self._mac.socket(port, self._port)
            pid = next((pid for pid in everybody if self._mac.has(pid, number)), None) if number else None
        else:
            pid = next((pid for pid in everybody if self._mac.holds(pid, port, self._port)), None)
        if pid is None:
            return UNKNOWN  # It belongs to somebody else, or has hung up already.
        found = self._problem_with(pid)
        if found is None:
            self._known = [pid, *(one for one in self._known if one != pid)][:_KEPT]
        return found

    def _problem_with(self, pid: int) -> str | None:
        if pid == self._app:
            return None
        if self._is_windows:
            assert self._win is not None
            return self._win._problem_with_pid(pid)
        if self._coalition is not None and self._mac.coalition(pid) == self._coalition:
            return FROM_AN_AGENT
        above: int | None = pid
        while above is not None and above > LAUNCHD:
            if above == os.getpid():
                return FROM_AN_AGENT
            above = self._mac.parent(above)
        return UNKNOWN if above is None else None  # `None` when somebody in between has gone just now.
