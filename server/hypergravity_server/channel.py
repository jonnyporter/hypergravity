"""The phone listener and its ordered, multiplexed ASGI streams."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from urllib.parse import unquote

from fastapi import FastAPI
from starlette.responses import JSONResponse
from starlette.types import Message, Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketDisconnect

from .devices import Devices
from .noise import HEADER, MAX_PACKET, VERSION, Channel, respond

Read = Callable[[], Awaitable[bytes]]
Write = Callable[[bytes], Awaitable[None]]
CHUNK = MAX_PACKET - 16 - 5
MAX_EVENT = 16 * 1024 * 1024
MAX_STREAMS = 16
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}


class _Stream:
    def __init__(self, peer: Phone, number: bytes, socket: bool, data: bytes) -> None:
        self.peer = peer
        self.number = number
        self.queue: asyncio.Queue[Message] = asyncio.Queue(4)
        self.socket = socket
        self.fragment = bytearray()
        self.complete = False
        self.sent_end = False
        self.lock = asyncio.Lock()
        scope: Scope = {
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "server": ("phone", 0),
            "client": (peer.host, 0),
            "phone": peer.device_id,
            "headers": [],
            "root_path": "",
            "query_string": b"",
        }
        if socket:
            if not re.fullmatch(rb"[A-Za-z0-9_-]{1,128}", data):
                raise ValueError("Invalid session")
            scope.update(type="websocket", scheme="wss", subprotocols=[],
                         path="/ws/sessions/" + data.decode("ascii"))
            self.queue.put_nowait({"type": "websocket.connect"})
        else:
            if len(data) > 8192:
                raise ValueError("Request line too long")
            head = json.loads(data)
            if not isinstance(head, dict) or head.get("method") not in METHODS:
                raise ValueError("Invalid request")
            target = head["path"]
            if not isinstance(target, str) or not target.startswith("/") or target.startswith("//"):
                raise ValueError("Invalid target")
            path, _, query = target.partition("?")
            content_type = head.get("content_type", "application/json").encode("ascii")
            if len(content_type) > 128 or not content_type.isascii() or any(c < 32 for c in content_type):
                raise ValueError("Invalid content type")
            scope.update(type="http", scheme="https", method=head["method"],
                         path=unquote(path, errors="strict"), raw_path=path.encode("ascii"),
                         query_string=query.encode("ascii"), headers=[(b"content-type", content_type)])
            if not head.get("body"):
                self.complete = True
                self.queue.put_nowait({"type": "http.request", "body": b"", "more_body": False})
        self.task = asyncio.create_task(self._run(scope))

    async def feed(self, kind: bytes, data: bytes) -> None:
        if self.complete or (self.socket and kind not in (b"M", b"F")):
            raise ValueError("Unexpected data")
        if self.socket:
            if len(self.fragment) + len(data) > MAX_EVENT:
                raise ValueError("Event too large")
            self.fragment.extend(data)
            if kind == b"M":
                return
            message = {"type": "websocket.receive", "text": self.fragment.decode()}
            self.fragment.clear()
        else:
            if kind not in (b"D", b"E"):
                raise ValueError("Unexpected body")
            self.complete = kind == b"E"
            message = {"type": "http.request", "body": data, "more_body": not self.complete}
        # Stop reading from the network if an upload outruns its consumer.
        if not self.task.done():
            await asyncio.wait_for(self.queue.put(message), timeout=30)

    async def write(self, message: Message) -> None:
        async with self.lock:
            kind = message["type"]
            if self.sent_end:
                raise ConnectionError("Stream closed")
            if kind == "http.response.start":
                headers = dict(message.get("headers", []))
                head = {"status": message["status"],
                        "content_type": headers.get(b"content-type", b"").decode("latin1")}
                await self.peer.send(b"R", self.number, json.dumps(head).encode())
            elif kind == "http.response.body":
                more = message.get("more_body", False)
                await self._chunks(message.get("body", b""), b"D", b"D" if more else b"E")
                self.sent_end = not more
            elif kind == "websocket.accept":
                await self.peer.send(b"A", self.number)
            elif kind == "websocket.send":
                await self._chunks(message["text"].encode(), b"M", b"F")
            elif kind == "websocket.close":
                await self.close(message.get("code", 1000))
            else:
                raise ValueError("Unsupported ASGI message")

    async def _chunks(self, body: bytes, part: bytes, last: bytes) -> None:
        for offset in range(0, max(len(body), 1), CHUNK):
            kind = part if offset + CHUNK < len(body) else last
            await self.peer.send(kind, self.number, body[offset:offset + CHUNK])

    async def close(self, code: int) -> None:
        self.sent_end = True
        await self.peer.send(b"X", self.number, str(code).encode())

    async def _run(self, scope: Scope) -> None:
        try:
            await self.peer.app(scope, self.queue.get, self.write)
        except asyncio.CancelledError:
            raise
        except Exception:
            # A partial answer must never become a successful end of stream.
            pass
        finally:
            self.peer.streams.pop(self.number, None)
            if not self.sent_end and not self.peer.closed:
                with suppress(Exception):
                    await self.close(1011)


class Phone:
    """A transport owns a Phone until EOF. No authentication state crosses connections."""

    def __init__(self, app: FastAPI, host: str, write: Write) -> None:
        self.app = app
        self.devices: Devices = app.state.devices
        self.host = host
        self.write = write
        self.lock = asyncio.Lock()
        self.streams: dict[bytes, _Stream] = {}
        self.closed = False
        self.device_id = ""
        self.channel: Channel
        self.highest = 0
        self.task: asyncio.Task[None] | None = None

    def abort(self) -> None:
        self.closed = True
        for stream in self.streams.values():
            stream.task.cancel()
        if self.task is not None:
            self.task.cancel()

    async def send(self, kind: bytes, number: bytes = b"", data: bytes = b"") -> None:
        async with self.lock:
            if self.closed:
                raise ConnectionError("Disconnected")
            try:
                async with asyncio.timeout(30):
                    await self.write(self.channel.seal(kind + number + data))
            except BaseException:
                # A cancelled write might already have consumed a nonce.
                self.abort()
                raise

    async def _read(self, read: Read) -> None:
        async with asyncio.timeout(10):
            hello = await read()
            if not hello.startswith(VERSION):
                return
            self.device_id = hello[len(VERSION):HEADER].hex()
            key = self.devices.lookup(self.device_id)
            reply, self.channel = respond(key, hello)
            await self.write(reply)
            confirm = self.channel.open(await read())
            if confirm.startswith(b"P"):
                paired = self.devices.enroll(self.device_id, confirm[1:].decode())
                await self.send(b"P", data=paired)
                return
            if confirm != b"C":
                return
            self.devices.attach(self.device_id, self.abort)
            await self.send(b"C")

        while not self.closed:
            async with asyncio.timeout(90):
                frame = self.channel.open(await read())
            self.devices.seen(self.device_id)
            if frame == b"?":
                await self.send(b".")
                continue
            if len(frame) < 5:
                raise ValueError("Short frame")
            kind, number, data = frame[:1], frame[1:5], frame[5:]
            if kind in (b"H", b"W"):
                sequence = int.from_bytes(number)
                if sequence <= self.highest or len(self.streams) >= MAX_STREAMS:
                    raise ValueError("Invalid stream")
                self.highest = sequence
                self.streams[number] = _Stream(self, number, kind == b"W", data)
            elif stream := self.streams.get(number):
                if kind == b"K":
                    stream.task.cancel()
                else:
                    await stream.feed(kind, data)
            elif int.from_bytes(number) > self.highest or kind not in (b"K", b"D", b"E"):
                raise ValueError("Unknown stream")

    async def run(self, read: Read) -> None:
        self.task = asyncio.create_task(self._read(read))
        try:
            await self.task
        except asyncio.CancelledError:
            if not self.closed:
                raise
        except (ValueError, KeyError, AttributeError, TypeError, RecursionError,
                OSError, TimeoutError, WebSocketDisconnect):
            pass
        finally:
            self.abort()
            self.devices.detach(self.device_id, self.abort)
            await asyncio.gather(*(s.task for s in self.streams.values()), return_exceptions=True)


class Listener:
    """The socket boundary. Only real IPv4 loopback connections may use the local API."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.connections = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        source = (scope.get("client") or (None,))[0]
        address = (scope.get("server") or (None,))[0]
        if scope["type"] == "websocket" and scope["path"] == "/v3" and not scope["query_string"]:
            socket = WebSocket(scope, receive, send)
            if self.connections >= 64:
                await socket.close()
                return
            self.connections += 1
            try:
                await socket.accept()
                phone = Phone(self.app, source or "phone", socket.send_bytes)
                await phone.run(socket.receive_bytes)
            finally:
                self.connections -= 1
                with suppress(WebSocketDisconnect, RuntimeError, OSError):
                    await socket.close(code=1008)
        elif source == address == "127.0.0.1":
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            response = JSONResponse({"detail": "Update the phone app."}, 426,
                                    headers={"Upgrade": "HG3", "Cache-Control": "no-store"})
            await response(scope, receive, send)
