"""One connection of a phone: the greeting, and after it many requests and open sessions at once.

What carries the packets, a socket or the relay, stays outside. It hands every packet that came to
`Phone.receive`, which never waits and never raises, and gives a `Line` to write on. CHANNEL.md
has the whole protocol on one page.
"""

from __future__ import annotations

import asyncio
import json
import logging
import traceback
from collections import deque
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import unquote

from starlette.types import ASGIApp, Message, Scope

from .devices import GUEST_PREFIX, Devices, Guest, NotKnown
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


class ReadInterrupted(Exception):
    """The source went away after the phone received the response headers."""


class PhoneLeft(ConnectionError):
    """There is nobody any more who could read this."""


class _BadStream(Exception):
    """Stream-scoped framing or encoding error that closes one stream without dropping the phone."""

    def __init__(self, code: int = BROKEN) -> None:
        super().__init__(str(code))
        self.code = code


def _parse_headers(raw: Any) -> list[tuple[bytes, bytes]]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        items = list(raw.items())
    elif isinstance(raw, list):
        items = []
        for entry in raw:
            if not isinstance(entry, list) or len(entry) != 2:
                raise ValueError("Invalid header entry")
            name, value = entry
            if not isinstance(name, str) or not isinstance(value, str):
                raise ValueError("Invalid header entry")
            items.append((name, value))
    else:
        raise ValueError("Invalid headers")
    return [
        (str(name).lower().encode("latin-1"), str(value).encode("latin-1"))
        for name, value in items
    ]


def _where(exc: BaseException) -> str:
    own = str(Path(__file__).parent)
    ours = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__) if f.filename.startswith(own)]
    return " < ".join(reversed(ours[-3:])) or "a library"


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
        except ReadInterrupted as exc:
            self.close(4503, str(exc))
        except Exception as exc:
            # Exceptions can quote the request, including a value from a file. Where in our code says enough.
            logger.error("A request of a phone failed: %s in %s", type(exc).__name__, _where(exc))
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
        elif kind in b"DEMTBF":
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
        raw_headers = told.get("raw_headers")
        headers = _parse_headers(told.get("headers") if raw_headers is None else raw_headers)
        try:
            raw_path = path.encode("utf-8")
            query_string = query.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise _BadStream(BROKEN) from exc
        self.start({
            **phone.scope,
            "type": "http",
            "http_version": "1.1",
            "scheme": "http",
            "method": str(told["method"]).upper(),
            "path": unquote(path),
            "raw_path": raw_path,
            "query_string": query_string,
            "headers": headers,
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
                pairs = [
                    [k.decode("latin-1").lower(), v.decode("latin-1")]
                    for k, v in message.get("headers", [])
                ]
                header_dict = {k: v for k, v in pairs}
                head: dict[str, Any] = {
                    "status": message["status"],
                    "headers": header_dict,
                }
                if len(pairs) != len(header_dict):
                    head["raw_headers"] = pairs
                encoded = json.dumps(head).encode()
                if len(encoded) > CHUNK:
                    detail = b'{"detail":"Response headers are too large."}'  # words: draft
                    fallback = {
                        "status": 502,
                        "headers": {
                            "content-type": "application/json",
                            "content-length": str(len(detail)),
                        },
                    }
                    self.phone.put(b"H", self.number, json.dumps(fallback).encode())
                    await self._write(detail, b"D", b"E")
                    self.leave()
                    return
                self.phone.put(b"H", self.number, encoded)
            elif message["type"] == "http.response.body":
                body, more = message.get("body", b""), message.get("more_body", False)
                if body or not more:
                    await self._write(body, b"D", b"D" if more else b"E")
                if not more:
                    self.leave()


class _Session(_Stream):
    def __init__(self, phone: Phone, number: int, data: bytes) -> None:
        super().__init__(phone, number)
        self._text = bytearray()
        self._is_binary: bool | None = None
        self._put({"type": "websocket.connect"})
        if data.startswith(b"{"):
            told = json.loads(data)
            if not isinstance(told, dict) or not isinstance(told.get("path"), str):
                raise ValueError("Invalid websocket open frame")
            raw_target = told["path"]
            raw_headers = told.get("raw_headers")
            headers = _parse_headers(told.get("headers") if raw_headers is None else raw_headers)
            raw_subprotocols = told.get("subprotocols")
            if raw_subprotocols is None:
                subprotocols: list[str] = []
            elif isinstance(raw_subprotocols, list) and all(isinstance(p, str) for p in raw_subprotocols):
                subprotocols = raw_subprotocols
            else:
                raise ValueError("Invalid subprotocols")
        else:
            raw_target = data.decode("utf-8")
            headers = []
            subprotocols = []
        path_part, _, query_part = raw_target.partition("?")
        if not path_part.startswith("/"):
            raise ValueError("Not a path")
        try:
            raw_path = path_part.encode("utf-8")
            query_string = query_part.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise _BadStream(BROKEN) from exc
        self.start({
            **phone.scope,
            "type": "websocket",
            "http_version": "1.1",
            "scheme": "ws",
            "path": unquote(path_part),
            "raw_path": raw_path,
            "query_string": query_string,
            "headers": headers,
            "subprotocols": subprotocols,
        })

    def _part(self, kind: bytes, data: bytes) -> None:
        if kind not in b"MTBF" or len(self._text) + len(data) > MAX_TEXT:
            raise ValueError("Unexpected part of a message")
        is_binary = kind in b"BF"
        if self._is_binary is None:
            self._is_binary = is_binary
        elif self._is_binary != is_binary:
            raise ValueError("Mixed text and binary frame parts")
        self._text += data
        self._held += FRAME + len(data)
        if kind in b"TF":
            payload, self._text, self._is_binary = bytes(self._text), bytearray(), None
            if is_binary:
                self._put({"type": "websocket.receive", "bytes": payload}, self._held)
            else:
                self._put({"type": "websocket.receive", "text": payload.decode("utf-8")}, self._held)
        elif not self._inbox:
            # A message may be longer than what can be on its way at once.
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
                subprotocol = message.get("subprotocol")
                extra = json.dumps({"subprotocol": subprotocol}).encode() if subprotocol else b""
                self.phone.put(b"W", self.number, extra)
            elif message["type"] == "websocket.send":
                raw = message.get("bytes")
                text = message.get("text")
                if raw is not None:
                    await self._write(bytes(raw), b"B", b"F")
                elif text is not None:
                    await self._write(text.encode("utf-8"), b"M", b"T")
                else:
                    raise ValueError("Empty websocket send")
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
        if self.device.startswith(GUEST_PREFIX):
            guest_id = self.device.removeprefix(GUEST_PREFIX)
            self.scope = {
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "server": ("guest", 0),
                "client": (self.address, 0),
                "root_path": "",
                # Set here and nowhere else; grants access to guest-scoped routes only.
                "guest": guest_id,
                "device_kind": "guest",
                "rights": "guest",
            }
        else:
            device_kind = self.devices.kind_of(self.device)
            rights = self.devices.rights_of(self.device)
            if rights is None:
                self.put(b"X", 0, UNKNOWN_PHONE.to_bytes(2))
                return self.end(politely=True)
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
        try:
            self.streams[number] = (_Request if kind == b"H" else _Session)(self, number, data)
        except _BadStream as exc:
            self.put(b"X", number, exc.code.to_bytes(2))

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
