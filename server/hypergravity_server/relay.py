"""The way in from far away: one connection to the relay, and the phones that meet this Mac there.

The relay passes on text without reading it. Every packet of the channel goes through it as
base64, so it sees sizes and times, and can cut a connection, but not more than that.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections import deque
from typing import Any
from urllib.parse import urlsplit

import websockets
import websockets.asyncio.client
from starlette.types import ASGIApp

from .channel import MAX_UNREAD, Phone
from .clients import RELAY_HOST
from .config import ServerConfig, decode_key, derive_key, encode_key
from .devices import Devices

logger = logging.getLogger("hypergravity.relay")

PING = '{"type":"wormhole_ping"}'
PING_SECONDS = 25.0
SOCKET_PING_SECONDS = 20.0
FIRST_PAUSE, LONGEST_PAUSE = 1.0, 30.0
# A packet of the channel in base64, and what the relay writes around it.
MAX_MESSAGE = 90_000
MAX_WAITING_BYTES = 1024 * 1024
MAX_PEERS = 16
# The way through the relay is longer than the one at home.
GREETING_SECONDS = 15.0

HOST_REPLACED = 4009


class _WithoutRedirects(websockets.asyncio.client.connect):
    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


def room_address(relay: str, room: str) -> str:
    parts = urlsplit(relay)
    return f"{'wss' if parts.scheme == 'https' else 'ws'}://{parts.netloc}/v1/wormhole/{room}"


class Room:
    """A place at the relay that this Mac holds open, and what comes to it there."""

    def __init__(self, url: str, name: str, host_secret: str, client_proof: str) -> None:
        self._address = room_address(url, name)
        host = derive_key(decode_key(host_secret), f"hypergravity-wormhole-host-v1:{name}")
        self._headers = {
            "X-Wormhole-Role": "host",
            "X-Wormhole-Host-Auth": encode_key(host),
            "X-Wormhole-Client-Auth": client_proof,
        }
        self.connected = False
        # Why it does not try again: another helper has the room, or the relay knows other proofs.
        self.parked_reason: str | None = None
        self._outgoing: deque[str] = deque()
        self._waiting_bytes = 0
        self._news, self._has_room = asyncio.Event(), asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._socket: Any = None

    # What a room is for.

    def came(self, peer: str, text: str) -> None:
        raise NotImplementedError

    def left(self, peer: str) -> None:
        raise NotImplementedError

    def all_left(self) -> None:
        """The line to the relay has ended, and with it every phone."""

    @property
    def is_over(self) -> bool:
        """Nobody needs this room any more."""
        return False

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._stay(), name="hg-relay")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    # ---------------------------------------------------------------- the line

    def tell(self, peer: str, text: str) -> None:
        self._put(json.dumps({"type": "wormhole_frame", "peer_id": peer, "envelope": text}))

    def _put(self, text: str) -> None:
        if self.connected:
            self._outgoing.append(text)
            self._waiting_bytes += len(text)
            self._news.set()
            if self._waiting_bytes > MAX_UNREAD:
                self._socket.transport.abort()  # The relay only writes and never reads.

    async def room(self) -> None:
        while self.connected and self._waiting_bytes > MAX_WAITING_BYTES:
            self._has_room.clear()
            await self._has_room.wait()

    async def _write(self, socket: Any) -> None:
        while True:
            while not self._outgoing:
                self._news.clear()
                await self._news.wait()
            text = self._outgoing.popleft()
            await socket.send(text)
            self._waiting_bytes -= len(text)
            self._has_room.set()

    async def _ping(self) -> None:
        while not self.is_over:
            await asyncio.sleep(PING_SECONDS)
            self._put(PING)
        self._socket.transport.abort()

    def _heard(self, raw: str | bytes) -> None:
        try:
            told = json.loads(raw)
            peer, what, text = told.get("peer_id"), told.get("type"), told.get("envelope")
        except (ValueError, AttributeError, RecursionError):
            return
        if not isinstance(peer, str) or not 0 < len(peer) <= 64:
            return
        if what == "wormhole_peer" and told.get("online") is False:
            self.left(peer)
        elif what == "wormhole_frame" and isinstance(text, str):
            self.came(peer, text)

    # ------------------------------------------------------------- staying there

    async def _stay(self) -> None:
        pause = FIRST_PAUSE
        while self.parked_reason is None and not self.is_over:
            began = time.monotonic()
            try:
                async with _WithoutRedirects(
                    self._address,
                    additional_headers=self._headers,
                    max_size=MAX_MESSAGE,
                    ping_interval=SOCKET_PING_SECONDS,
                    ping_timeout=SOCKET_PING_SECONDS,
                    close_timeout=1,
                ) as socket:
                    await self._serve(socket)
            except websockets.exceptions.InvalidStatus as exc:
                if exc.response.status_code == 403:
                    self.parked_reason = "room_auth_mismatch"
                logger.warning("The relay refused this Mac (HTTP %s)", exc.response.status_code)
            except (OSError, TimeoutError, websockets.exceptions.WebSocketException) as exc:
                logger.warning("No connection to the relay: %s", type(exc).__name__)
            if time.monotonic() - began > LONGEST_PAUSE:
                pause = FIRST_PAUSE  # It worked for a while, so this is a new problem.
            if self.parked_reason is None:
                await asyncio.sleep(pause)
                pause = min(pause * 2, LONGEST_PAUSE)

    async def _serve(self, socket: Any) -> None:
        self._socket = socket
        self.connected = True
        helpers = [asyncio.create_task(self._write(socket)), asyncio.create_task(self._ping())]
        try:
            async for raw in socket:
                self._heard(raw)
        finally:
            self.connected = False
            self._has_room.set()
            self.all_left()
            for helper in helpers:
                helper.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
            self._outgoing.clear()
            self._waiting_bytes = 0
            if socket.close_code == HOST_REPLACED:
                self.parked_reason = "host_superseded"
                logger.error("Another helper has taken this Mac's place at the relay")


class _Peer:
    """The line to one phone in the room."""

    address = RELAY_HOST

    def __init__(self, relay: Relay, name: str) -> None:
        self._relay, self._name = relay, name

    def write(self, packet: bytes) -> None:
        self._relay.tell(self._name, base64.b64encode(packet).decode("ascii"))

    @property
    def unread(self) -> int:
        return 0  # Counted for all phones together, in `Room.tell`.

    async def room(self) -> None:
        await self._relay.room()

    def close(self, *, politely: bool = False) -> None:
        # The relay cannot be asked to close the line of a phone. Nothing at all says it.
        self._relay.phones.pop(self._name, None)
        self._relay.tell(self._name, "")


class Relay(Room):
    """The room in the pairing code. Everything in it goes through the channel."""

    def __init__(self, app: ASGIApp, devices: Devices, config: ServerConfig, url: str) -> None:
        super().__init__(url, config.wormhole_room_id, config.wormhole_host_secret, config.wormhole_client_proof)
        self._app, self._devices = app, devices
        self.phones: dict[str, Phone] = {}

    def came(self, peer: str, text: str) -> None:
        try:
            packet = base64.b64decode(text, validate=True)
        except ValueError:
            return  # Not a packet, so no phone sent it.
        phone = self.phones.get(peer)
        if phone is None:
            while len(self.phones) >= MAX_PEERS:
                waiting = [p for p in self.phones.values() if not p.is_known]
                (waiting or list(self.phones.values()))[0].end()
            phone = Phone(self._app, self._devices, _Peer(self, peer), greeting=GREETING_SECONDS)
            self.phones[peer] = phone
        phone.receive(packet)

    def left(self, peer: str) -> None:
        if (phone := self.phones.get(peer)) is not None:
            phone.end()

    def all_left(self) -> None:
        for phone in list(self.phones.values()):
            phone.end()
