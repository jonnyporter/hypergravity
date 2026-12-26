"""A phone for the tests: the other half of the channel, written apart from the one in the app."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import websockets
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from hypergravity_server.channel import CHUNK, FRAME, HEAD, WINDOW
from hypergravity_server.config import decode_key
from hypergravity_server.devices import VERSION, device_id, secret_id
from hypergravity_server.noise import KEY, Channel, NoiseError, Symmetric, agree, public


class Initiator:
    """The side of the handshake that calls."""

    def __init__(
        self, own: X25519PrivateKey, mac: bytes, prologue: bytes, payload: bytes,
        *, ephemeral: X25519PrivateKey | None = None,
    ) -> None:
        self._own, self._ephemeral = own, ephemeral or X25519PrivateKey.generate()
        self._state = state = Symmetric(prologue, mac)
        state.mix_ephemeral(public(self._ephemeral))
        state.mix_key(agree(self._ephemeral, mac))
        me = state.encrypt(public(own))
        state.mix_key(agree(own, mac))
        self.message = public(self._ephemeral) + me + state.encrypt(payload)

    def finish(self, secret: bytes, answer: bytes) -> tuple[bytes, Channel]:
        state, theirs = self._state, answer[:KEY]
        state.mix_ephemeral(theirs)
        state.mix_key(agree(self._ephemeral, theirs))
        state.mix_key(agree(self._own, theirs))
        state.mix_secret(secret)
        payload = state.decrypt(answer[KEY:])
        ours, others = state.split()
        return payload, Channel(send=ours, receive=others)


@dataclass
class Keys:
    """What a phone keeps after it has read a pairing code."""

    mac: bytes
    secret: bytes
    own: X25519PrivateKey = field(default_factory=X25519PrivateKey.generate)

    @classmethod
    def from_code(cls, link: str) -> Keys:
        told = dict(parse_qsl(urlsplit(link).query))
        return cls(decode_key(told["mac"]), decode_key(told["invite"]))

    @property
    def id(self) -> str:
        return device_id(public(self.own))

    def greet(self) -> Greeting:
        return Greeting(self)


class Greeting:
    def __init__(self, keys: Keys) -> None:
        self._keys = keys
        self._noise = Initiator(keys.own, keys.mac, VERSION, secret_id(keys.secret))
        self.hello = VERSION + self._noise.message

    def finish(self, answer: bytes) -> Channel:
        payload, channel = self._noise.finish(self._keys.secret, answer)
        if payload != self._keys.mac:
            raise NoiseError("Another Mac")
        return channel


class Refused(ConnectionError):
    """The Mac does not know this phone."""


class Left(ConnectionError):
    """The connection is gone, or the Mac gave up on this stream."""


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


class Stream:
    def __init__(self, phone: PhoneClient, number: int) -> None:
        self.phone, self.number = phone, number
        self.frames: asyncio.Queue[tuple[bytes, bytes]] = asyncio.Queue()
        self.may_send, self.can_send = WINDOW, asyncio.Event()
        self.taken = 0

    async def next(self) -> tuple[bytes, bytes]:
        kind, data = await self.frames.get()
        if kind == b"X":
            self.frames.put_nowait((kind, data))
            raise Left(int.from_bytes(data[:2]))
        self.taken += FRAME + len(data) if kind in b"DEMTBF" else 0
        if self.taken >= WINDOW // 4:
            self.phone.put(b"G", self.number, self.taken.to_bytes(4))
            self.taken = 0
        return kind, data

    async def write(self, data: bytes, part: bytes, last: bytes) -> None:
        for start in range(0, max(len(data), 1), CHUNK):
            piece = data[start : start + CHUNK]
            while self.may_send < FRAME + len(piece):
                self.can_send.clear()
                await self.can_send.wait()
            self.may_send -= FRAME + len(piece)
            self.phone.put(last if start + CHUNK >= len(data) else part, self.number, piece)
            await self.phone.drain()

    # ------------------------------------------------------------- requests

    async def head(self) -> tuple[int, dict[str, str]]:
        kind, data = await self.next()
        assert kind == b"H", kind
        told = json.loads(data)
        return told["status"], told["headers"]

    async def body(self) -> AsyncIterator[bytes]:
        while True:
            kind, data = await self.next()
            assert kind in b"DE", kind
            yield data
            if kind == b"E":
                return

    # ------------------------------------------------------------- sessions

    async def send_json(self, value: Any) -> None:
        await self.write(json.dumps(value).encode(), b"M", b"T")

    async def receive_json(self) -> Any:
        text = b""
        while True:
            kind, data = await self.next()
            assert kind in b"MT", kind
            text += data
            if kind == b"T":
                return json.loads(text)

    def close(self, code: int = 1000) -> None:
        self.phone.put(b"X", self.number, code.to_bytes(2))


class PhoneClient:
    """One connection over anything that takes and gives packets."""

    def __init__(self, channel: Channel, write: Callable[[bytes], None], drain: Callable[[], Any]) -> None:
        self.channel, self._write, self._drain = channel, write, drain
        self.streams: dict[int, Stream] = {}
        self.last = 0
        self.pongs = 0
        self.ended = asyncio.Event()

    def put(self, kind: bytes, number: int, data: bytes = b"") -> None:
        self._write(self.channel.seal(kind + number.to_bytes(4) + data))

    async def drain(self) -> None:
        await self._drain()

    def introduce(self, **about: Any) -> None:
        self.put(b"N", 0, json.dumps({"name": "Phone of a test", "model": "iPhone", "app": "3", **about}).encode())

    def came(self, packet: bytes) -> None:
        frame = self.channel.open(packet)
        kind, number, data = frame[:1], int.from_bytes(frame[1:HEAD]), frame[HEAD:]
        if kind == b"Q":
            self.pongs += 1
        elif kind == b"X" and number == 0:
            self.end()
        elif (stream := self.streams.get(number)) is None:
            return
        elif kind == b"G":
            stream.may_send += int.from_bytes(data)
            stream.can_send.set()
        else:
            stream.frames.put_nowait((kind, data))

    def end(self) -> None:
        self.ended.set()
        for stream in self.streams.values():
            stream.frames.put_nowait((b"X", (1006).to_bytes(2)))
            stream.may_send = 1 << 62
            stream.can_send.set()

    def open(self, kind: bytes, data: bytes) -> Stream:
        if self.ended.is_set():
            raise Left(1006)
        self.last += 1
        stream = self.streams[self.last] = Stream(self, self.last)
        self.put(kind, self.last, data)
        return stream

    async def start(self, method: str, path: str, *, body: bytes | None = None, headers: Any = None) -> Stream:
        head = {"method": method, "path": path, "headers": headers or {}, "body": body is not None}
        stream = self.open(b"H", json.dumps(head).encode())
        if body is not None:
            await stream.write(body, b"D", b"E")
        return stream

    async def request(self, method: str, path: str, *, json: Any = None, body: bytes | None = None) -> Reply:
        headers = None
        if json is not None:
            body, headers = _dumped(json), {"content-type": "application/json"}
        stream = await self.start(method, path, body=body, headers=headers)
        status, told = await stream.head()
        parts = [part async for part in stream.body()]
        del self.streams[stream.number]
        return Reply(status, told, b"".join(parts))

    async def get(self, path: str) -> Reply:
        return await self.request("GET", path)

    async def websocket(self, path: str) -> Stream:
        stream = self.open(b"W", path.encode())
        kind, _ = await stream.next()
        assert kind == b"W", kind
        return stream


def _dumped(value: Any) -> bytes:
    return json.dumps(value).encode()


class DoorPhone(PhoneClient):
    """Over a socket, as at home."""

    writer: asyncio.StreamWriter

    @classmethod
    async def connect(
        cls, keys: Keys, port: int, *, host: str = "127.0.0.1", sock: socket.socket | None = None, **about: Any
    ) -> DoorPhone:
        """`sock` is one that is connected already."""
        reader, writer = await (
            asyncio.open_connection(host, port) if sock is None else asyncio.open_connection(sock=sock)
        )
        writer.transport.set_write_buffer_limits(high=1 << 20)
        try:
            greeting = keys.greet()
            writer.write(len(greeting.hello).to_bytes(2) + greeting.hello)
            answer = await _packet(reader)
            if answer == b"\0":
                raise Refused

            def write(packet: bytes) -> None:
                if not writer.transport.is_closing():
                    writer.write(len(packet).to_bytes(2) + packet)

            phone = cls(greeting.finish(answer), write, writer.drain)
        except BaseException:
            writer.close()
            raise
        phone.writer = writer
        phone.introduce(**about)
        phone._reading = asyncio.create_task(phone._read(reader))  # type: ignore[attr-defined]
        return phone

    async def _read(self, reader: asyncio.StreamReader) -> None:
        try:
            while True:
                self.came(await _packet(reader))
        except (OSError, EOFError, NoiseError):
            pass
        finally:
            self.end()
            self.writer.close()

    async def leave(self) -> None:
        self.writer.close()
        await self.ended.wait()


class RelayPhone(PhoneClient):
    """Through the relay, as from far away."""

    @classmethod
    async def connect(cls, link: str, *, keys: Keys | None = None, **about: Any) -> RelayPhone:
        told, keys = dict(parse_qsl(urlsplit(link).query)), keys or Keys.from_code(link)
        socket = await websockets.connect(
            f"{told['relay'].replace('http', 'ws', 1)}/v1/wormhole/{told['place']}",
            additional_headers={"X-Wormhole-Role": "client", "X-Wormhole-Auth": told["proof"]},
            compression=None,
        )
        outgoing: asyncio.Queue[str] = asyncio.Queue()
        writing = asyncio.create_task(_pass_on(outgoing, socket))
        try:
            greeting = keys.greet()
            outgoing.put_nowait(base64.b64encode(greeting.hello).decode())
            packets = _from_relay(socket)
            answer = await anext(packets)
            if answer == b"\0":
                raise Refused
            channel = greeting.finish(answer)
        except (StopAsyncIteration, NoiseError) as exc:
            raise Left("No answer") from exc
        finally:
            if "channel" not in locals():
                writing.cancel()
                await socket.close()

        async def drain() -> None:
            while outgoing.qsize() > 16:
                await asyncio.sleep(0)

        phone = cls(channel, lambda p: outgoing.put_nowait(base64.b64encode(p).decode()), drain)
        phone.socket, phone.writing = socket, writing
        phone.introduce(**about)
        phone.reading = asyncio.create_task(phone._read(packets))
        return phone

    async def _read(self, packets: AsyncIterator[bytes]) -> None:
        try:
            async for packet in packets:
                self.came(packet)
        except NoiseError:
            pass
        finally:
            self.end()
            self.writing.cancel()
            await self.socket.close()

    async def leave(self) -> None:
        await self.socket.close()
        await self.ended.wait()


async def _pass_on(outgoing: asyncio.Queue[str], socket: Any) -> None:
    try:
        while True:
            await socket.send(await outgoing.get())
    except websockets.ConnectionClosed:
        pass


async def _from_relay(socket: Any) -> AsyncIterator[bytes]:
    """The packets, without what the relay says itself. An empty one is the end."""
    try:
        async for text in socket:
            if not text:
                return
            if text.startswith("{"):
                if json.loads(text).get("online") is False:
                    return
                continue
            yield base64.b64decode(text, validate=True)
    except websockets.ConnectionClosed:
        pass


async def _packet(reader: asyncio.StreamReader) -> bytes:
    return await reader.readexactly(int.from_bytes(await reader.readexactly(2)))
