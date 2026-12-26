"""One connection of a phone: the greeting, and after it many requests and open sessions at once.

What carries the packets, a socket or the relay, stays outside. It hands every packet that came to
`Phone.receive`, which never waits and never raises, and gives a `Line` to write on. CHANNEL.md
has the whole protocol on one page.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from typing import Any, Protocol
from urllib.parse import unquote

from starlette.types import ASGIApp, Message, Scope

from .devices import Devices, Guest, NotKnown
from .noise import MAX_PACKET, TAG, Channel

logger = logging.getLogger("hypergravity.channel")

HEAD = 5
CHUNK = MAX_PACKET - TAG - HEAD
# What may be on its way in one stream before the other side has taken it. Each frame counts a little
# more than its bytes, so many small ones cannot fill the memory either.
WINDOW = 1024 * 1024
FRAME = 256
MAX_TEXT = 16 * 1024 * 1024
MAX_STREAMS = 128
MAX_INTRODUCTION = 1024
MAX_REASON = 123  # As a WebSocket has it.
# Much more than all streams of a phone may have on their way. Whoever lets so much pile up only
# writes and never reads.
MAX_UNREAD = 64 * 1024 * 1024

GREETING_SECONDS = 5.0
QUIET_SECONDS = 75.0

# The only answer that is not protected: this phone, or this code, is not known here.
NOT_KNOWN = b"\0"

WENT_AWAY, BROKEN, BUSY, UNKNOWN_PHONE = 1006, 1011, 1013, 4401


class Line(Protocol):
    address: str

    def write(self, packet: bytes) -> None: ...

    @property
    def unread(self) -> int:
        """Bytes that were written and are still here."""

    async def room(self) -> None:
        """Returns once most of what was written is on its way."""

    def close(self, *, politely: bool = False) -> None:
        """At once, or `politely` after what was written."""


class PhoneLeft(ConnectionError):
    """There is nobody any more who could read this."""


class _Stream:
    """One request or one open session, as the app sees it: an ASGI connection."""

    def __init__(self, phone: Phone, number: int) -> None:
        self.phone, self.number = phone, number
        self.left = False
        self._inbox: deque[tuple[Message, int]] = deque()
        self._news = asyncio.Event()
        self._may_send, self._can_send = WINDOW, asyncio.Event()
        # Held is what came of a text that is not whole yet, while the app has older things to take.
        self._may_come, self._taken, self._held = WINDOW, 0, 0
        self._sending = asyncio.Lock()

    def start(self, scope: Scope) -> None:
        self.phone.devices.run(self._run(scope))

    async def _run(self, scope: Scope) -> None:
        try:
            await self.phone.app(scope, self.receive, self.send)
        except PhoneLeft:
            pass
        except Exception as exc:
            # Exceptions can quote the request, including a value from a file.
            logger.error("A request of a phone failed: %s", type(exc).__name__)
        finally:
            # An answer that broke off must never look like a whole one.
            self.close(BROKEN)

    # ---------------------------------------------------------- from the phone

    def came(self, kind: bytes, data: bytes) -> None:
        if kind == b"G" and len(data) == 4:
            self._may_send += int.from_bytes(data)
            self._can_send.set()
        elif kind == b"X":
            self.leave(int.from_bytes(data[:2]) or WENT_AWAY)
        elif kind in b"DEMT":
            self._may_come -= FRAME + len(data)
            if self._may_come < 0:
                raise ValueError("More than was allowed")
            self._part(kind, data)
        else:
            raise ValueError("Unknown frame")

    def _part(self, kind: bytes, data: bytes) -> None:
        raise NotImplementedError

    def _put(self, message: Message, size: int = 0) -> None:
        self._inbox.append((message, size))
        self._news.set()

    def _took(self, size: int) -> None:
        """The phone may send as much again. Told in larger pieces, not for every packet."""
        self._taken += size
        if self._taken >= WINDOW // 4 and not self.left:
            self._may_come += self._taken
            self.phone.put(b"G", self.number, self._taken.to_bytes(4))
            self._taken = 0

    def leave(self, code: int = WENT_AWAY) -> None:
        """The phone has gone, or does not want the rest. The app finds out the way it would from
        any web server, so that work which has begun is brought to its end."""
        if not self.left:
            self.left = True
            self.phone.streams.pop(self.number, None)
            self._put(self._goodbye(code))
            self._can_send.set()

    def _goodbye(self, code: int) -> Message:
        raise NotImplementedError

    async def receive(self) -> Message:
        while not self._inbox:
            self._news.clear()
            await self._news.wait()
        message, size = self._inbox[0]
        if message["type"].endswith("disconnect"):
            return message
        self._inbox.popleft()
        if not self._inbox:
            size, self._held = size + self._held, 0
        self._took(size)
        return message

    # ------------------------------------------------------------- to the phone

    async def send(self, message: Message) -> None:
        raise NotImplementedError

    async def _write(self, data: bytes, part: bytes, last: bytes) -> None:
        """In pieces, each as soon as the phone and the line have room for it."""
        start, whole = 0, False
        try:
            while not whole:
                piece = data[start : start + CHUNK]
                cost = FRAME + len(piece)
                while self._may_send < cost and not self.left:
                    self._can_send.clear()
                    await self._can_send.wait()
                if not self.left:
                    await self.phone.line.room()
                if self.left:
                    raise PhoneLeft
                start += len(piece)
                whole = start >= len(data)
                self._may_send -= cost
                self.phone.put(last if whole else part, self.number, piece)
        finally:
            if start and not whole:
                self.close(BROKEN)

    def close(self, code: int, reason: str = "") -> None:
        """Tells the phone, unless everything has been said."""
        if not self.left:
            words = reason.encode()[:MAX_REASON].decode(errors="ignore")
            self.phone.put(b"X", self.number, code.to_bytes(2) + words.encode())
            self.leave(code)


class _Request(_Stream):
    def __init__(self, phone: Phone, number: int, head: bytes) -> None:
        super().__init__(phone, number)
        told = json.loads(head)
        path, _, query = str(told["path"]).partition("?")
        if not path.startswith("/"):
            raise ValueError("Not a path")
        self._complete = not told.get("body")
        if self._complete:
            self._put({"type": "http.request", "body": b"", "more_body": False})
        self.start({
            **phone.scope,
            "type": "http",
            "http_version": "1.1",
            "scheme": "http",
            "method": str(told["method"]).upper(),
            "path": unquote(path),
            "raw_path": path.encode("ascii"),
            "query_string": query.encode("ascii"),
            "headers": [
                (str(name).lower().encode("latin-1"), str(value).encode("latin-1"))
                for name, value in dict(told.get("headers") or {}).items()
            ],
        })

    def _part(self, kind: bytes, data: bytes) -> None:
        if self._complete or kind not in b"DE":
            raise ValueError("Unexpected part of a request")
        self._complete = kind == b"E"
        self._put({"type": "http.request", "body": data, "more_body": not self._complete}, FRAME + len(data))

    def _goodbye(self, code: int) -> Message:
        return {"type": "http.disconnect"}

    async def send(self, message: Message) -> None:
        async with self._sending:
            if self.left:
                raise PhoneLeft
            if message["type"] == "http.response.start":
                head = {
                    "status": message["status"],
                    "headers": {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in message.get("headers", [])},
                }
                self.phone.put(b"H", self.number, json.dumps(head).encode())
            elif message["type"] == "http.response.body":
                body, more = message.get("body", b""), message.get("more_body", False)
                if body or not more:
                    await self._write(body, b"D", b"D" if more else b"E")
                if not more:
                    self.leave()


class _Session(_Stream):
    def __init__(self, phone: Phone, number: int, path: bytes) -> None:
        super().__init__(phone, number)
        self._text = bytearray()
        self._put({"type": "websocket.connect"})
        name = path.decode("ascii")
        self.start({
            **phone.scope,
            "type": "websocket",
            "http_version": "1.1",
            "scheme": "ws",
            "path": unquote(name),
            "raw_path": path,
            "query_string": b"",
            "headers": [],
            "subprotocols": [],
        })

    def _part(self, kind: bytes, data: bytes) -> None:
        if kind not in b"MT" or len(self._text) + len(data) > MAX_TEXT:
            raise ValueError("Unexpected part of a text")
        self._text += data
        self._held += FRAME + len(data)
        if kind == b"T":
            text, self._text = self._text.decode(), bytearray()
            self._put({"type": "websocket.receive", "text": text}, self._held)
        elif not self._inbox:
            # A text may be longer than what can be on its way at once.
            self._took(self._held)
        else:
            return
        self._held = 0

    def _goodbye(self, code: int) -> Message:
        return {"type": "websocket.disconnect", "code": code}

    async def send(self, message: Message) -> None:
        async with self._sending:
            if self.left:
                raise PhoneLeft
            if message["type"] == "websocket.accept":
                self.phone.put(b"W", self.number)
            elif message["type"] == "websocket.send":
                text = message.get("text")
                await self._write(message["bytes"] if text is None else text.encode(), b"M", b"T")
            elif message["type"] == "websocket.close":
                self.close(message.get("code") or 1000, message.get("reason") or "")


class Phone:
    """A phone on one line. Whatever is not right ends it for good, and the phone has to greet
    again on a new line with new keys."""

    def __init__(self, app: ASGIApp, devices: Devices, line: Line, *, greeting: float = GREETING_SECONDS) -> None:
        self.app, self.devices, self.line = app, devices, line
        self.device = ""
        self.address = line.address
        self.streams: dict[int, _Stream] = {}
        self.scope: Scope = {}
        self._guest: Guest | None = None
        self._channel: Channel | None = None
        self._highest = 0
        self.has_ended = False
        self._loop = asyncio.get_running_loop()
        self._heard = self._loop.time()
        self._watch = self._loop.call_later(greeting, self.end)

    @property
    def has_greeted(self) -> bool:
        """The first message was right. It may still be an old one that somebody sends again."""
        return self._channel is not None

    @property
    def is_known(self) -> bool:
        return bool(self.device)

    def receive(self, packet: bytes) -> None:
        if self.has_ended:
            return
        self._heard = self._loop.time()
        try:
            self._take(packet)
        except Exception as exc:
            level = logging.WARNING if self.is_known else logging.DEBUG
            logger.log(level, "Ended a line: %s", type(exc).__name__)
            self.end()

    def _take(self, packet: bytes) -> None:
        if self._channel is None:
            return self._greet(packet)
        frame = self._channel.open(packet)
        if len(frame) < HEAD:
            raise ValueError("Too short for a frame")
        kind, number, data = frame[:1], int.from_bytes(frame[1:HEAD]), frame[HEAD:]
        if not self.is_known:
            self._introduce(kind, data)
        elif kind == b"P":
            self.put(b"Q", 0)
        elif kind in b"HW":
            self._open(kind, number, data)
        elif (stream := self.streams.get(number)) is not None:
            stream.came(kind, data)
        elif not 0 < number <= self._highest:
            raise ValueError("Not a stream")

    def _greet(self, packet: bytes) -> None:
        try:
            self._guest = self.devices.meet(packet)
        except NotKnown:
            self.line.write(NOT_KNOWN)
            return self.end(politely=True)
        self._channel = self._guest.channel
        self.line.write(self._guest.answer)

    def _introduce(self, kind: bytes, data: bytes) -> None:
        """The first packet after the greeting. Only now it is sure who this is."""
        about = json.loads(data) if kind == b"N" and len(data) <= MAX_INTRODUCTION else None
        if self._guest is None or not isinstance(about, dict):
            raise ValueError("Not an introduction")
        try:
            self.devices.welcome(self._guest, about, self)
        except NotKnown:
            self.put(b"X", 0, UNKNOWN_PHONE.to_bytes(2))
            return self.end(politely=True)
        self._guest = None
        device_kind = self.devices.kind_of(self.device)
        rights = self.devices.rights_of(self.device)
        self.scope = {
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "server": ("phone", 0),
            "client": (self.address, 0),
            "root_path": "",
            # Set here and nowhere else. It takes the place of the token of this Mac.
            "phone": self.device,
            "device_kind": device_kind or "phone",
            "rights": rights,
        }
        self._watch.cancel()
        self._watch = self._loop.call_later(QUIET_SECONDS, self._check)

    def _open(self, kind: bytes, number: int, data: bytes) -> None:
        if number <= self._highest:
            raise ValueError("A stream is only opened once")
        self._highest = number
        if len(self.streams) >= MAX_STREAMS:
            return self.put(b"X", number, BUSY.to_bytes(2))
        self.streams[number] = (_Request if kind == b"H" else _Session)(self, number, data)

    def _check(self) -> None:
        """A phone that sleeps or lost its network says nothing, so it is only noticed by the quiet."""
        rest = self._heard + QUIET_SECONDS - self._loop.time()
        if rest > 0:
            self._watch = self._loop.call_later(rest, self._check)
        else:
            self.end()

    def put(self, kind: bytes, number: int, data: bytes = b"") -> None:
        """Sealed and written in one go, so the packets go out in the order they are counted."""
        if not self.has_ended and self._channel is not None:
            self.line.write(self._channel.seal(kind + number.to_bytes(4) + data))
            if self.line.unread > MAX_UNREAD:
                self.end()

    def end(self, *, politely: bool = False) -> None:
        if self.has_ended:
            return
        self.has_ended = True
        self._watch.cancel()
        for stream in list(self.streams.values()):
            stream.leave()
        self.devices.gone(self)
        self.line.close(politely=politely)
