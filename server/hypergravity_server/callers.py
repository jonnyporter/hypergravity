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

logger = logging.getLogger("hypergravity.callers")

# words: draft. Both are read in Terminal, or by an agent. The first when an agent, or a command of one,
# has started `hyg`. The second when macOS doesn't show us the program, as with `sudo hyg`.
FROM_AN_AGENT = "An agent started this program, so it can\u2019t use Hypergravity."
UNKNOWN = "Hypergravity can\u2019t tell which program this is. Try again without sudo."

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


class Callers:
    def __init__(self, port: int, *, started_by_app: bool) -> None:
        self._port, self._mac = port, _Mac()
        self._app = os.getppid() if started_by_app else None
        # When macOS has started the app, everything in this coalition comes from the app or from this helper.
        # Started in Terminal, both are in the one of Terminal, with the person's own programs.
        is_apart = self._app is not None and self._mac.parent(self._app) == LAUNCHD
        self._coalition = self._mac.coalition(os.getpid()) if is_apart else None
        self._has_seen_app = False
        # Who was let in is looked at first. It is only faster, nobody is trusted because of it.
        self._known: list[int] = []

    @classmethod
    def when_possible(cls, port: int, *, started_by_app: bool) -> Callers | None:
        """Nothing, and a line in the log, on a macOS that answers in another way. Then the token alone counts."""
        with suppress(OSError, AttributeError, struct.error):
            with socket.create_server((_HERE, 0)) as server:
                there = server.getsockname()[1]
                with socket.create_connection((_HERE, there)) as here:
                    callers, me = cls(port, started_by_app=started_by_app), os.getpid()
                    if callers._mac.holds(me, here.getsockname()[1], there) and callers._mac.coalition(me):
                        return callers
        if sys.platform == "darwin":
            logger.warning("macOS doesn't tell which program is calling")
        return None

    def is_app(self, host: str, port: int) -> bool:
        """Only the app that launched this helper. No fallback for an unknown caller."""
        return host == _HERE and self._app is not None and self._mac.holds(self._app, port, self._port)

    async def problem(self, host: str, port: int) -> str | None:
        """Why the program that calls from there is sent away. `None` for one that the person uses."""
        if host != _HERE:
            return UNKNOWN  # A program may also call from the address this Mac has in the network.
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
        everybody = (*self._known, *self._mac.programs())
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
        if self._coalition is not None and self._mac.coalition(pid) == self._coalition:
            return FROM_AN_AGENT
        above: int | None = pid
        while above is not None and above > LAUNCHD:
            if above == os.getpid():
                return FROM_AN_AGENT
            above = self._mac.parent(above)
        return UNKNOWN if above is None else None  # `None` when somebody in between has gone just now.
