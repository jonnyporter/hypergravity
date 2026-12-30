"""Outbound client for talking to a paired computer over the HG3 Noise channel.

Matches `shared/Networking/MacChannel.swift` and `channel.py`, carrying multiplexed HTTP requests
and WebSocket streams over a direct TCP socket or the Wormhole relay.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import socket
import sys
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlsplit

import websockets
import websockets.asyncio.client
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from .. import __version__
from ..channel import CHUNK, FRAME, HEAD, MAX_STREAMS, MAX_TEXT, WINDOW
from ..config import decode_key, get_hostname
from ..devices import VERSION, secret_id
from ..noise import MAX_PACKET, Channel, Initiator, NoiseError
from ..relay import MAX_MESSAGE, SOCKET_PING_SECONDS, room_address

MAX_REPLY_BYTES = 16 * 1024 * 1024
DEFAULT_QUIET_SECONDS = 20.0
DEFAULT_PING_TIMEOUT = 5.0
LONGEST_GREETING_SECONDS = 10.0


_CONNECT_SUPPORTS_PROXY = "proxy" in inspect.signature(
    websockets.asyncio.client.connect.__init__
).parameters


class _WithoutRedirects(websockets.asyncio.client.connect):
    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


class MacChannelError(ConnectionError):
    """A failure opening, authenticating, or reading from a paired computer channel."""

    def __init__(
        self,
        message: str,
        *,
        kind: str = "ended",
        code: int | None = None,
        reason: str = "",
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.code = code
        self.reason = reason


class ClientLine(Protocol):
    address: str

    async def open(self) -> None: ...

    def write(self, packet: bytes) -> None: ...

    async def read(self) -> bytes: ...

    async def room(self) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class PeerKeys:
    """Keys held by this Mac when dialing a paired computer."""

    mac: bytes = field(repr=False)
    secret: bytes = field(repr=False)
    own: X25519PrivateKey = field(default_factory=X25519PrivateKey.generate)

    def greet(self) -> tuple[bytes, Initiator]:
        noise = Initiator(self.own, self.mac, VERSION, secret_id(self.secret))
        return VERSION + noise.message, noise

    def finish(self, noise: Initiator, answer: bytes) -> Channel:
        payload, channel = noise.finish(self.secret, answer)
        if payload != self.mac:
            raise MacChannelError("Unexpected peer identity.", kind="not_known")
        return channel


def parse_pairing_uri(uri: str) -> dict[str, str | None]:
    """Extract pairing fields from a `hypergravity://pair?...` URI without logging secrets."""
    parts = urlsplit(uri)
    if parts.scheme != "hypergravity" or parts.netloc != "pair":
        raise ValueError("Not a Hypergravity pairing link.")
    fields = dict(parse_qsl(parts.query, keep_blank_values=False))
    for required in ("server_id", "mac", "invite"):
        if not fields.get(required):
            raise ValueError(f"Pairing link is missing {required}.")
    return {
        "server_id": fields["server_id"],
        "name": fields.get("name") or "Computer",  # words: draft
        "mac": fields["mac"],
        "invite": fields["invite"],
        "lan_url": fields.get("lan") or None,
        "tailscale_url": fields.get("tailscale") or None,
        "relay_url": fields.get("relay") or None,
        "room_id": fields.get("place") or None,
        "client_proof": fields.get("proof") or None,
    }


def _parse_tcp_target(url: str) -> tuple[str, int]:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise MacChannelError("Invalid peer address.", kind="ended")
    if parts.username is not None or parts.password is not None:
        raise MacChannelError("Peer address can’t include credentials.", kind="ended")
    try:
        port = parts.port
    except ValueError as exc:
        raise MacChannelError("Invalid peer port.", kind="ended") from exc
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return parts.hostname, port


class SocketLine:
    """Direct TCP line to a peer's HG3 Noise door."""

    def __init__(self, url: str) -> None:
        self._host, self._port = _parse_tcp_target(url)
        self.address = self._host
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._closed = False

    async def open(self) -> None:
        try:
            reader, writer = await asyncio.open_connection(self._host, self._port)
        except OSError as exc:
            raise MacChannelError("Couldn’t connect to the paired computer.", kind="ended") from exc  # words: draft
        if self._closed:
            writer.close()
            raise MacChannelError("Connection closed.", kind="ended")
        writer.transport.set_write_buffer_limits(high=1 << 20)
        sock = writer.get_extra_info("socket")
        if sock is not None:
            with suppress(OSError):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._reader = reader
        self._writer = writer

    def write(self, packet: bytes) -> None:
        if self._closed or self._writer is None or self._writer.transport.is_closing():
            return
        self._writer.write(len(packet).to_bytes(2, "big") + packet)

    async def read(self) -> bytes:
        reader = self._reader
        if self._closed or reader is None:
            raise MacChannelError("Connection closed.", kind="ended")
        try:
            header = await reader.readexactly(2)
            size = int.from_bytes(header, "big")
            if size == 0 or size > MAX_PACKET:
                raise MacChannelError("Invalid packet size.", kind="ended")
            return await reader.readexactly(size)
        except MacChannelError:
            raise
        except (asyncio.IncompleteReadError, OSError, EOFError) as exc:
            raise MacChannelError("Connection ended.", kind="ended") from exc

    async def room(self) -> None:
        writer = self._writer
        if self._closed or writer is None or writer.transport.is_closing():
            return
        with suppress(ConnectionError, OSError):
            await writer.drain()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        writer, self._writer = self._writer, None
        self._reader = None
        if writer is not None:
            writer.transport.abort()


class RelayLine:
    """Relay WebSocket line passing opaque base64 Noise packets."""

    def __init__(self, relay_url: str, room_id: str, client_proof: str) -> None:
        self._address = room_address(relay_url, room_id)
        self._headers = {
            "X-Wormhole-Role": "client",
            "X-Wormhole-Auth": client_proof,
        }
        self.address = "wormhole"
        self._socket: Any = None
        self._outgoing: deque[str] = deque()
        self._news = asyncio.Event()
        self._has_room = asyncio.Event()
        self._writer_task: asyncio.Task[None] | None = None
        self._closed = False

    async def open(self) -> None:
        connect_kwargs: dict[str, Any] = {
            "additional_headers": self._headers,
            "max_size": MAX_MESSAGE,
            "ping_interval": SOCKET_PING_SECONDS,
            "ping_timeout": SOCKET_PING_SECONDS,
            "compression": None,
            "close_timeout": 1,
        }
        host = (urlsplit(self._address).hostname or "").lower()
        if _CONNECT_SUPPORTS_PROXY and host in {"127.0.0.1", "localhost", "::1"}:
            connect_kwargs["proxy"] = None
        try:
            conn = _WithoutRedirects(self._address, **connect_kwargs)
            ws = await conn.__aenter__()
        except websockets.exceptions.InvalidStatus as exc:
            status = exc.response.status_code
            raise MacChannelError(f"Relay refused connection ({status}).", kind="relay") from exc
        except (OSError, TimeoutError, websockets.exceptions.WebSocketException) as exc:
            raise MacChannelError("Couldn’t reach relay.", kind="relay") from exc
        if self._closed:
            with suppress(Exception):
                await ws.close()
            raise MacChannelError("Connection closed.", kind="ended")
        self._socket = ws
        self._writer_task = asyncio.get_running_loop().create_task(self._pump(ws))

    async def _pump(self, ws: Any) -> None:
        try:
            while not self._closed:
                while not self._outgoing and not self._closed:
                    self._news.clear()
                    await self._news.wait()
                if self._closed:
                    return
                text = self._outgoing.popleft()
                await ws.send(text)
                if len(self._outgoing) <= 16:
                    self._has_room.set()
        except (websockets.ConnectionClosed, OSError, asyncio.CancelledError):
            self.close()

    def write(self, packet: bytes) -> None:
        if self._closed or self._socket is None:
            return
        self._outgoing.append(base64.b64encode(packet).decode("ascii"))
        self._news.set()

    async def read(self) -> bytes:
        ws = self._socket
        if self._closed or ws is None:
            raise MacChannelError("Connection closed.", kind="ended")
        try:
            while True:
                text = await ws.recv()
                if not text:
                    raise MacChannelError("Connection ended.", kind="ended")
                if isinstance(text, bytes):
                    raise MacChannelError("Unexpected binary relay frame.", kind="relay")
                if text.startswith("{"):
                    try:
                        control = json.loads(text)
                    except ValueError:
                        continue
                    if isinstance(control, dict) and control.get("online") is False:
                        raise MacChannelError("The paired computer isn’t online.", kind="relay")  # words: draft
                    continue
                try:
                    return base64.b64decode(text, validate=True)
                except ValueError as exc:
                    raise MacChannelError("Invalid relay packet.", kind="relay") from exc
        except MacChannelError:
            raise
        except (websockets.ConnectionClosed, OSError) as exc:
            raise MacChannelError("Relay connection closed.", kind="ended") from exc

    async def room(self) -> None:
        while not self._closed and len(self._outgoing) > 16:
            self._has_room.clear()
            await self._has_room.wait()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._news.set()
        self._has_room.set()
        writer_task, self._writer_task = self._writer_task, None
        if writer_task is not None:
            writer_task.cancel()
        ws, self._socket = self._socket, None
        if ws is not None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            loop.create_task(_close_ws_quietly(ws))


async def _close_ws_quietly(ws: Any) -> None:
    with suppress(Exception):
        await ws.close()


@dataclass(frozen=True)
class PeerReply:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


class _StreamState:
    def __init__(self, number: int) -> None:
        self.number = number
        self.frames: deque[tuple[bytes, bytes]] = deque()
        self.end: MacChannelError | None = None
        self.eof = False
        self.has_head = False
        self.may_send = WINDOW
        self.may_come = WINDOW
        self.taken = 0
        self.heard = time.monotonic()
        self.reader_event = asyncio.Event()
        self.writer_event = asyncio.Event()
        self.write_lock = asyncio.Lock()


class PeerWsStream:
    """One multiplexed WebSocket stream carried over a `MacClient` channel."""

    def __init__(self, client: MacClient, stream: _StreamState) -> None:
        self._client = client
        self._stream = stream

    async def __aenter__(self) -> PeerWsStream:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def send_text(self, text: str) -> None:
        data = text.encode("utf-8")
        if len(data) > MAX_TEXT:
            raise MacChannelError("Message is too large.", kind="too_large")
        await self._client._write(data, self._stream, b"M", b"T")

    async def send_json(self, value: Any) -> None:
        await self.send_text(json.dumps(value))

    async def receive_bytes(self) -> bytes:
        buf = bytearray()
        while True:
            kind, data = await self._client._next(self._stream)
            if kind not in (b"M", b"T"):
                await self._client._stop(self._stream, MacChannelError("Unexpected frame.", kind="ended"))
                raise MacChannelError("Unexpected frame.", kind="ended")
            buf.extend(data)
            if len(buf) > MAX_TEXT:
                err = MacChannelError("Message is too large.", kind="too_large")
                await self._client._stop(self._stream, err)
                raise err
            if kind == b"T":
                return bytes(buf)

    async def receive_text(self) -> str:
        return (await self.receive_bytes()).decode("utf-8")

    async def receive_json(self) -> Any:
        return json.loads(await self.receive_text())

    async def close(self, code: int = 1000, reason: str = "") -> None:
        await self._client._stop(
            self._stream,
            MacChannelError(reason or "Closed.", kind="closed", code=code, reason=reason),
            code=code,
            reason=reason,
        )


def peer_endpoints(
    *,
    lan_url: str | None = None,
    tailscale_url: str | None = None,
    relay_url: str | None = None,
    room_id: str | None = None,
    client_proof: str | None = None,
) -> list[tuple[str, Callable[[], ClientLine]]]:
    """Build ordered transports: LAN first, Tailscale next, relay last."""
    endpoints: list[tuple[str, Callable[[], ClientLine]]] = []
    if lan_url:
        endpoints.append(("lan", lambda url=lan_url: SocketLine(url)))
    if tailscale_url:
        endpoints.append(("tailscale", lambda url=tailscale_url: SocketLine(url)))
    if relay_url and room_id and client_proof:
        endpoints.append(
            (
                "relay",
                lambda r=relay_url, room=room_id, proof=client_proof: RelayLine(r, room, proof),
            )
        )
    return endpoints


class MacClient:
    """Async HG3 Noise client supporting concurrent HTTP requests and WebSocket streams."""

    def __init__(
        self,
        keys: PeerKeys,
        *,
        about: dict[str, str] | None = None,
        endpoints: list[tuple[str, Callable[[], ClientLine]]] | None = None,
        line_factory: Callable[[], ClientLine] | None = None,
        quiet_seconds: float = DEFAULT_QUIET_SECONDS,
        ping_timeout: float = DEFAULT_PING_TIMEOUT,
        max_reply: int = MAX_REPLY_BYTES,
    ) -> None:
        self._keys = keys
        self._about = dict(
            about or {"name": get_hostname(), "model": "Mac" if sys.platform == "darwin" else "Computer", "app": __version__}
        )
        if endpoints is not None:
            self._endpoints = list(endpoints)
        elif line_factory is not None:
            self._endpoints = [("direct", line_factory)]
        else:
            self._endpoints = []
        self._quiet_seconds = quiet_seconds
        self._ping_timeout = ping_timeout
        self._max_reply = max_reply

        self._line: ClientLine | None = None
        self._noise: Channel | None = None
        self._route: str | None = None
        self._opening: asyncio.Task[None] | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._ping_task: asyncio.Task[None] | None = None
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._sent = self._heard = time.monotonic()
        self._asked: float | None = None
        self._last = 0
        self._streams: dict[int, _StreamState] = {}

    @classmethod
    def for_peer(
        cls,
        *,
        own_key: str,
        mac_key: str,
        secret: str,
        lan_url: str | None = None,
        tailscale_url: str | None = None,
        relay_url: str | None = None,
        room_id: str | None = None,
        client_proof: str | None = None,
        about: dict[str, str] | None = None,
    ) -> MacClient:
        keys = PeerKeys(
            mac=decode_key(mac_key),
            secret=decode_key(secret),
            own=X25519PrivateKey.from_private_bytes(decode_key(own_key)),
        )
        return cls(
            keys,
            about=about,
            endpoints=peer_endpoints(
                lan_url=lan_url,
                tailscale_url=tailscale_url,
                relay_url=relay_url,
                room_id=room_id,
                client_proof=client_proof,
            ),
        )

    @property
    def is_connected(self) -> bool:
        return self._line is not None and self._noise is not None

    @property
    def route(self) -> str | None:
        return self._route

    async def __aenter__(self) -> MacClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def connect(self, timeout: float = LONGEST_GREETING_SECONDS) -> None:
        if self.is_connected:
            return
        if self._opening is None or self._opening.done():
            self._opening = asyncio.get_running_loop().create_task(self._open_any(timeout))
        await asyncio.shield(self._opening)

    async def _open_any(self, timeout: float) -> None:
        try:
            if not self._endpoints:
                raise MacChannelError("No address configured for the paired computer.", kind="ended")  # words: draft
            deadline = time.monotonic() + timeout
            count = len(self._endpoints)
            last_error: MacChannelError | None = None
            for idx, (route, factory) in enumerate(self._endpoints):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise last_error or MacChannelError(
                        "Timed out connecting to the paired computer.", kind="timed_out"  # words: draft
                    )
                left = count - idx
                # Split the budget across fallbacks so a blackholed LAN cannot block Tailscale or relay.
                attempt_timeout = remaining if left == 1 else remaining / left
                line = factory()
                try:
                    await self._open_line(route, line, attempt_timeout)
                    return
                except MacChannelError as exc:
                    line.close()
                    if exc.kind == "not_known":
                        raise
                    last_error = exc
            raise last_error or MacChannelError("Couldn’t connect to the paired computer.", kind="ended")  # words: draft
        finally:
            self._opening = None

    async def _open_line(self, route: str, line: ClientLine, timeout: float) -> None:
        succeeded = False
        try:
            async with asyncio.timeout(timeout):
                await line.open()
                hello, noise_init = self._keys.greet()
                line.write(hello)
                await line.room()
                answer = await line.read()
                if answer == b"\0":
                    raise MacChannelError("The paired computer didn’t recognize this device.", kind="not_known")  # words: draft
                channel = self._keys.finish(noise_init, answer)
            succeeded = True
        except TimeoutError as exc:
            raise MacChannelError("Timed out connecting to the paired computer.", kind="timed_out") from exc  # words: draft
        except NoiseError as exc:
            raise MacChannelError("Noise handshake failed.", kind="not_known") from exc
        except MacChannelError:
            raise
        except Exception as exc:
            raise MacChannelError("Couldn’t connect to the paired computer.", kind="ended") from exc  # words: draft
        finally:
            if not succeeded and self._line is not line:
                # Close on cancellation (BaseException) as well as handshake failures.
                line.close()

        self._line = line
        self._noise = channel
        self._route = route
        self._sent = self._heard = time.monotonic()
        self._asked = None
        self._last = 0
        self._put(b"N", 0, json.dumps(self._about).encode("utf-8"))
        self._reader_task = asyncio.get_running_loop().create_task(self._read_loop(line))
        self._ping_task = asyncio.get_running_loop().create_task(self._ping_loop(line))

    async def disconnect(self) -> None:
        opening, self._opening = self._opening, None
        if opening is not None and not opening.done():
            opening.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await opening
        if self._line is not None:
            self._lost(self._line, MacChannelError("Disconnected.", kind="ended"))
        tasks = list(self._background_tasks)
        self._background_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        await self.disconnect()

    def _lost(self, ended: ClientLine, error: MacChannelError) -> None:
        ended.close()
        if self._line is not ended:
            return
        self._line = None
        self._noise = None
        self._route = None
        reader_task, self._reader_task = self._reader_task, None
        ping_task, self._ping_task = self._ping_task, None
        current = None
        with suppress(RuntimeError):
            current = asyncio.current_task()
        for task in (reader_task, ping_task):
            if task is not None and task is not current and not task.done():
                task.cancel()
        for stream in list(self._streams.values()):
            self._finish(stream, error)

    async def _read_loop(self, line: ClientLine) -> None:
        try:
            while self._line is line:
                packet = await line.read()
                if not self._came(packet, line):
                    return
        except asyncio.CancelledError:
            raise
        except MacChannelError as exc:
            self._lost(line, exc)
        except Exception:
            self._lost(line, MacChannelError("Connection ended.", kind="ended"))

    async def _ping_loop(self, line: ClientLine) -> None:
        try:
            while self._line is line:
                # A long stream of words keeps us awake, but the server also needs to hear from us.
                quiet = time.monotonic() - min(self._sent, self._heard)
                if quiet < self._quiet_seconds:
                    await asyncio.sleep(self._quiet_seconds - quiet)
                    continue
                if self._asked is not None and self._asked > self._heard:
                    waited = time.monotonic() - self._asked
                    if waited < self._ping_timeout:
                        await asyncio.sleep(self._ping_timeout - waited)
                        continue
                    self._lost(line, MacChannelError("The paired computer stopped answering.", kind="timed_out"))  # words: draft
                    return
                self._asked = time.monotonic()
                self._put(b"P", 0)
                await asyncio.sleep(self._ping_timeout)
        except asyncio.CancelledError:
            return

    def _put(self, kind: bytes, number: int, data: bytes = b"") -> None:
        line = self._line
        noise = self._noise
        if line is None or noise is None:
            return
        try:
            packet = noise.seal(kind + number.to_bytes(4, "big") + data)
        except (ValueError, NoiseError):
            self._lost(line, MacChannelError("Packet could not be sealed.", kind="ended"))
            return
        self._sent = time.monotonic()
        line.write(packet)

    def _came(self, packet: bytes, current: ClientLine) -> bool:
        if self._line is not current or self._noise is None:
            return False
        try:
            frame = self._noise.open(packet)
        except NoiseError:
            self._lost(current, MacChannelError("Packet could not be opened.", kind="ended"))
            return False
        if not self._take(frame, current):
            self._lost(current, MacChannelError("Invalid frame from the paired computer.", kind="ended"))  # words: draft
            return False
        return self._line is current

    def _take(self, frame: bytes, current: ClientLine) -> bool:
        if len(frame) < HEAD:
            return False
        self._heard = time.monotonic()
        kind = frame[:1]
        number = int.from_bytes(frame[1:HEAD], "big")
        data = frame[HEAD:]
        if kind == b"Q":
            return True
        if number == 0:
            if kind == b"X":
                self._lost(
                    current,
                    MacChannelError("The paired computer didn’t recognize this device.", kind="not_known"),  # words: draft
                )
            return False
        stream = self._streams.get(number)
        if stream is None:
            return number <= self._last
        stream.heard = time.monotonic()
        if kind == b"G":
            if len(data) != 4:
                return False
            stream.may_send += int.from_bytes(data, "big")
            stream.writer_event.set()
        elif kind == b"X":
            if len(data) < 2:
                return False
            code = int.from_bytes(data[:2], "big")
            reason = data[2:].decode("utf-8", errors="replace")
            self._finish(
                stream,
                MacChannelError(
                    reason or f"Stream closed ({code}).",
                    kind="closed",
                    code=code,
                    reason=reason,
                ),
            )
        elif kind in (b"H", b"W"):
            if stream.has_head:
                return False
            stream.has_head = True
            stream.frames.append((kind, data))
            stream.reader_event.set()
        elif kind in (b"D", b"E", b"M", b"T"):
            stream.may_come -= FRAME + len(data)
            if not stream.has_head or stream.may_come < 0:
                return False
            stream.frames.append((kind, data))
            if kind == b"E":
                stream.eof = True
                self._streams.pop(stream.number, None)
            stream.reader_event.set()
        else:
            return False
        return True

    def _finish(self, stream: _StreamState, error: MacChannelError) -> None:
        if stream.end is not None:
            return
        stream.end = error
        self._streams.pop(stream.number, None)
        stream.reader_event.set()
        stream.writer_event.set()

    async def _stop(
        self,
        stream: _StreamState,
        error: MacChannelError,
        *,
        code: int = 1000,
        reason: str = "",
    ) -> None:
        if stream.end is not None:
            return
        if not stream.eof:
            trimmed = reason.encode("utf-8")[:123]
            self._put(b"X", stream.number, code.to_bytes(2, "big") + trimmed)
        self._finish(stream, error)

    async def _begin(self, kind: bytes, head: bytes, timeout: float) -> _StreamState:
        if len(head) > CHUNK:
            raise MacChannelError("Request header is too large.", kind="too_large")
        await self.connect(timeout=min(timeout, LONGEST_GREETING_SECONDS))
        deadline = time.monotonic() + timeout
        while len(self._streams) >= MAX_STREAMS:
            if time.monotonic() >= deadline:
                raise MacChannelError("Too many open requests.", kind="timed_out")
            await asyncio.sleep(0.02)
        if not self.is_connected:
            raise MacChannelError("Not connected.", kind="ended")
        self._last += 1
        stream = _StreamState(self._last)
        self._streams[stream.number] = stream
        self._put(kind, stream.number, head)
        return stream

    async def _next(self, stream: _StreamState, *, timeout: float | None = None) -> tuple[bytes, bytes]:
        while not stream.frames:
            if stream.end is not None:
                raise stream.end
            if stream.eof:
                raise MacChannelError("Stream ended.", kind="ended")
            stream.reader_event.clear()
            if stream.frames or stream.end is not None or stream.eof:
                continue
            if timeout is None:
                await stream.reader_event.wait()
            else:
                try:
                    await asyncio.wait_for(stream.reader_event.wait(), timeout=timeout)
                except TimeoutError as exc:
                    err = MacChannelError("The paired computer timed out.", kind="timed_out")  # words: draft
                    await self._stop(stream, err, code=1000)
                    raise err from exc
        kind, data = stream.frames.popleft()
        if kind not in (b"H", b"W"):
            stream.taken += FRAME + len(data)
        if stream.taken >= WINDOW // 4 and stream.end is None and not stream.eof:
            stream.may_come += stream.taken
            self._put(b"G", stream.number, stream.taken.to_bytes(4, "big"))
            stream.taken = 0
        return kind, data

    async def _write(self, data: bytes, stream: _StreamState, part: bytes, whole: bytes) -> None:
        async with stream.write_lock:
            start = 0
            total = len(data)
            while True:
                piece = data[start : start + CHUNK]
                cost = FRAME + len(piece)
                while stream.may_send < cost and stream.end is None and not stream.eof:
                    stream.writer_event.clear()
                    if stream.may_send >= cost or stream.end is not None or stream.eof:
                        break
                    await stream.writer_event.wait()
                line = self._line
                if line is None:
                    raise MacChannelError("Connection ended.", kind="ended")
                await line.room()
                if stream.end is not None:
                    raise stream.end
                if stream.eof:
                    raise MacChannelError("Stream ended.", kind="ended")
                stream.may_send -= cost
                start += len(piece)
                is_last = start >= total
                self._put(whole if is_last else part, stream.number, piece)
                if is_last:
                    return

    def _track_task(self, coro: Any) -> asyncio.Task[None]:
        task = asyncio.get_running_loop().create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def _send_body(self, body: bytes, stream: _StreamState) -> None:
        try:
            await self._write(body, stream, b"D", b"E")
        except MacChannelError as exc:
            await self._stop(stream, exc)
        except Exception as exc:
            await self._stop(
                stream,
                MacChannelError(f"Send failed: {type(exc).__name__}", kind="ended"),
            )

    async def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        body: bytes | None = None,
        timeout: float = 30.0,
    ) -> PeerReply:
        req_headers = dict(headers or {})
        payload = body
        if json_body is not None:
            payload = json.dumps(json_body).encode("utf-8")
            if not any(k.lower() == "content-type" for k in req_headers):
                req_headers["content-type"] = "application/json"
        head_bytes = json.dumps(
            {
                "method": method.upper(),
                "path": path,
                "headers": req_headers,
                "body": payload is not None,
            }
        ).encode("utf-8")
        stream = await self._begin(b"H", head_bytes, timeout)
        sender_task: asyncio.Task[None] | None = None
        if payload is not None:
            sender_task = self._track_task(self._send_body(payload, stream))
        try:
            deadline = time.monotonic() + timeout
            kind, data = await self._next(stream, timeout=max(0.01, deadline - time.monotonic()))
            if kind != b"H":
                err = MacChannelError("Unexpected response frame.", kind="ended")
                await self._stop(stream, err)
                raise err
            meta = json.loads(data.decode("utf-8"))
            status = int(meta["status"])
            resp_headers = {str(k): str(v) for k, v in dict(meta.get("headers") or {}).items()}
            whole = bytearray()
            while True:
                remaining = max(0.01, deadline - time.monotonic())
                kind, piece = await self._next(stream, timeout=remaining)
                if kind not in (b"D", b"E"):
                    err = MacChannelError("Unexpected response body frame.", kind="ended")
                    await self._stop(stream, err)
                    raise err
                if len(whole) + len(piece) > self._max_reply:
                    err = MacChannelError("Reply from the paired computer is too large.", kind="too_large")  # words: draft
                    await self._stop(stream, err)
                    raise err
                whole.extend(piece)
                if kind == b"E":
                    return PeerReply(status=status, headers=resp_headers, body=bytes(whole))
        finally:
            if sender_task is not None and not sender_task.done():
                sender_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await sender_task
            self._streams.pop(stream.number, None)

    async def get(self, path: str, *, timeout: float = 30.0) -> PeerReply:
        return await self.request("GET", path, timeout=timeout)

    async def open_ws(self, path: str, *, timeout: float = 10.0) -> PeerWsStream:
        try:
            raw_path = path.encode("ascii")
        except UnicodeEncodeError as exc:
            raise MacChannelError("WebSocket path must be ASCII.", kind="ended") from exc
        stream = await self._begin(b"W", raw_path, timeout)
        try:
            kind, _ = await self._next(stream, timeout=timeout)
        except BaseException:
            if not stream.eof and stream.end is None:
                self._put(b"X", stream.number, (1000).to_bytes(2, "big"))
            self._finish(stream, MacChannelError("Closed.", kind="closed", code=1000))
            raise
        if kind != b"W":
            err = MacChannelError("Unexpected WebSocket ack frame.", kind="ended")
            await self._stop(stream, err)
            raise err
        return PeerWsStream(self, stream)
