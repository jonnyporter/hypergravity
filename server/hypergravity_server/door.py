"""The only way in from the network. Behind it is the channel for phones and nothing else.

The web server of the helper listens on 127.0.0.1 alone, for programs on this Mac.
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections import Counter
from collections.abc import Sequence
from contextlib import suppress
from http import HTTPStatus

from starlette.types import ASGIApp

from .before import Before
from .channel import HEAD, MAX_INTRODUCTION, Phone
from .clients import route_of
from .devices import HELLO_SIZE, Devices
from .noise import MAX_PACKET, TAG

# Of those who have not shown yet that they are a phone of this Mac. Each way in has its own
# places, so somebody in the Wi-Fi cannot lock out a phone that comes through a private network.
# So have those whose greeting was right, which nobody can make who does not know this Mac.
MAX_WAITING = 128
_READ_AHEAD = 256 * 1024
_POLITE_SECONDS, _POLITE_BYTES = 2.0, 32 << 20


class _Socket:
    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self._writer = writer
        self.address: str = (writer.get_extra_info("peername") or ("",))[0]

    def write(self, packet: bytes) -> None:
        # Until the reading ends it too, a connection that is lost takes no more. The loop of the
        # helper makes an error of that, which would reach the app as something else than the end.
        if not self._writer.transport.is_closing():
            self._writer.write(len(packet).to_bytes(2) + packet)

    @property
    def unread(self) -> int:
        return self._writer.transport.get_write_buffer_size()

    async def room(self) -> None:
        with suppress(ConnectionError):  # Whoever reads finds out as well, and ends it.
            await self._writer.drain()

    def close(self, *, politely: bool = False) -> None:
        if politely:
            self._writer.close()
            asyncio.get_running_loop().call_later(_POLITE_SECONDS, self._writer.transport.abort)
        else:
            self._writer.transport.abort()


class Door:
    def __init__(self, app: ASGIApp, devices: Devices, before: Before) -> None:
        self._app, self._devices, self._before = app, devices, before
        self._servers: list[asyncio.Server] = []
        self._waiting: list[Phone] = []

    @property
    def _server(self) -> asyncio.Server | None:
        return self._servers[0] if self._servers else None

    async def open(self, listener: socket.socket | Sequence[socket.socket]) -> None:
        sockets = [listener] if isinstance(listener, socket.socket) else list(listener)
        for sock in sockets:
            server = await asyncio.start_server(self._visit, sock=sock, limit=_READ_AHEAD, backlog=128)
            self._servers.append(server)

    def close(self) -> None:
        for server in self._servers:
            server.close()
        self._servers.clear()
        for phone in list(self._waiting):
            phone.end()

    async def _visit(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        phone = Phone(self._app, self._devices, _Socket(writer))
        self._waiting.append(phone)
        self._keep_few(phone)
        try:
            size = await reader.readexactly(2)
            if int.from_bytes(size) != HELLO_SIZE:
                return await self._send_away(size, reader, writer, phone.address)
            phone.receive(await reader.readexactly(HELLO_SIZE))
            self._keep_few(phone)
            while not phone.has_ended:
                length = int.from_bytes(await reader.readexactly(2))
                if length > (MAX_PACKET if phone.is_known else HEAD + MAX_INTRODUCTION + TAG):
                    return
                phone.receive(await reader.readexactly(length))
                if phone.is_known:
                    self._forget(phone)
        except (EOFError, OSError, asyncio.LimitOverrunError):
            pass  # It left, or never comes to an end.
        finally:
            self._forget(phone)
            phone.end()

    def _forget(self, phone: Phone) -> None:
        if phone in self._waiting:
            self._waiting.remove(phone)

    def _keep_few(self, newest: Phone) -> None:
        """Strangers cannot take all the places. The one who waits longest goes first, of the
        address that has the most, so a phone gets in while somebody else opens hundreds."""
        place = route_of(newest.address), newest.has_greeted
        rivals = [one for one in self._waiting if (route_of(one.address), one.has_greeted) == place]
        if len(rivals) <= MAX_WAITING:
            return
        address = Counter(one.address for one in rivals).most_common(1)[0][0]
        longest = next(one for one in rivals if one.address == address)
        self._forget(longest)
        longest.end()

    async def _send_away(
        self, first: bytes, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, address: str
    ) -> None:
        """An app from before version 3 speaks HTTP. So does a browser, which gets the same."""
        head = first + await reader.readuntil(b"\r\n\r\n")
        if b" HTTP/1." not in head.split(b"\r\n")[0]:
            return
        status, told = self._before.at_the_door(head, address)
        body = json.dumps(told).encode()
        writer.write((
            f"HTTP/1.1 {HTTPStatus(status)} {HTTPStatus(status).phrase}\r\nUpgrade: HG3\r\n"
            "Content-Type: application/json\r\nCache-Control: no-store\r\nConnection: close\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        ).encode() + body)
        with suppress(TimeoutError):
            # The answer only arrives when what is still on its way, such as a large body, is taken.
            async with asyncio.timeout(_POLITE_SECONDS):
                await writer.drain()
                writer.write_eof()
                left = _POLITE_BYTES
                while left > 0 and (more := await reader.read(65536)):
                    left -= len(more)
