"""The only way in from the network. Behind it is the channel for phones and nothing else.

The web server of the helper listens on 127.0.0.1 alone, for programs on this Mac.
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections import Counter
from contextlib import suppress

from starlette.types import ASGIApp

from .channel import MAX_INTRODUCTION, Phone
from .clients import route_of
from .devices import HELLO_SIZE, Devices
from .noise import MAX_PACKET

# Of those who have not shown yet that they are a phone of this Mac. Each way in has its own
# places, so somebody in the Wi-Fi cannot lock out a phone that comes through a private network.
# So have those whose greeting was right, which nobody can make who does not know this Mac.
MAX_WAITING = 128
_READ_AHEAD = 256 * 1024
_POLITE_SECONDS = 2.0

# DRAFT. An app from before version 3 speaks HTTP. It shows the sentence as it is.
_UPDATE = json.dumps({"detail": "Update Hypergravity on this device."}).encode()
_TOO_OLD = (
    b"HTTP/1.1 426 Upgrade Required\r\nUpgrade: HG3\r\nContent-Type: application/json\r\n"
    b"Cache-Control: no-store\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(_UPDATE)
) + _UPDATE


class _Socket:
    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self._writer = writer
        self.address: str = (writer.get_extra_info("peername") or ("",))[0]

    def write(self, packet: bytes) -> None:
        self._writer.write(len(packet).to_bytes(2) + packet)

    @property
    def unread(self) -> int:
        return self._writer.transport.get_write_buffer_size()

    async def room(self) -> None:
        await self._writer.drain()

    def close(self, *, politely: bool = False) -> None:
        if politely:
            self._writer.close()
            asyncio.get_running_loop().call_later(_POLITE_SECONDS, self._writer.transport.abort)
        else:
            self._writer.transport.abort()


class Door:
    def __init__(self, app: ASGIApp, devices: Devices) -> None:
        self._app, self._devices = app, devices
        self._server: asyncio.Server | None = None
        self._waiting: list[Phone] = []

    async def open(self, listener: socket.socket) -> None:
        self._server = await asyncio.start_server(self._visit, sock=listener, limit=_READ_AHEAD, backlog=128)

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
        for phone in list(self._waiting):
            phone.end()

    async def _visit(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        phone = Phone(self._app, self._devices, _Socket(writer))
        self._waiting.append(phone)
        self._keep_few(phone)
        try:
            size = int.from_bytes(await reader.readexactly(2))
            if size != HELLO_SIZE:
                return await self._send_away(reader, writer)
            phone.receive(await reader.readexactly(size))
            self._keep_few(phone)
            while True:
                size = int.from_bytes(await reader.readexactly(2))
                if size > (MAX_PACKET if phone.is_known else MAX_INTRODUCTION):
                    return
                phone.receive(await reader.readexactly(size))
                if phone.is_known:
                    self._forget(phone)
        except (EOFError, OSError):
            pass  # It left.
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

    async def _send_away(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(_TOO_OLD)
        with suppress(TimeoutError):
            # Taking what is still on its way, a little of it, lets the answer arrive.
            async with asyncio.timeout(_POLITE_SECONDS):
                await writer.drain()
                writer.write_eof()
                for _ in range(16):
                    if not await reader.read(65536):
                        break
