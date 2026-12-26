"""Somebody in the middle, and strangers who want to keep the phone out.

Whatever is done to the packets, there are only two outcomes: the right data, or a line that ends.
And nothing that a phone asked for once is ever done twice.
"""

from __future__ import annotations

import asyncio
import os
import random
import socket
import struct
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from hypergravity_server import door as door_module
from hypergravity_server.channel import Phone
from hypergravity_server.config import decode_key, load_or_create_config
from hypergravity_server.devices import HELLO_SIZE, Devices
from hypergravity_server.noise import NoiseError
from tests.phone import DoorPhone, Keys, Left, PhoneClient
from tests.test_channel import _answer, _body, _until, echo, serving

RUNS = int(os.environ.get("HYPERGRAVITY_ATTACK_RUNS", "800"))

TRICKS = ("drop", "twice", "swap", "change", "cut", "longer", "reflect", "old", "delay", "mix", "swallow all")


class Wire:
    """Both ends of one line, with somebody in between."""

    address = "192.168.1.20"
    unread = 0

    def __init__(self, middle: Middle, name: int, app: Any, book: Devices) -> None:
        self.middle, self.name = middle, name
        self.mac = Phone(app, book, self)
        self.phone: PhoneClient | None = None
        self.answer: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        self.closed = asyncio.Event()

    # The side of the Mac.
    def write(self, packet: bytes) -> None:
        self.middle.take(self, "phone", packet)

    async def room(self) -> None:
        await asyncio.sleep(0)

    def close(self, *, politely: bool = False) -> None:
        asyncio.get_running_loop().call_soon(self.end)

    def end(self) -> None:
        self.closed.set()
        self.mac.end()
        if not self.answer.done():
            self.answer.cancel()
        if self.phone is not None:
            self.phone.end()

    def deliver(self, to: str, packet: bytes) -> None:
        if self.closed.is_set():
            return
        if to == "mac":
            self.mac.receive(packet)
        elif self.phone is not None:
            try:
                self.phone.came(packet)
            except NoiseError:
                self.end()
        elif not self.answer.done():
            self.answer.set_result(packet)

    # The side of the phone.
    async def connect(self, keys: Keys) -> PhoneClient:
        greeting = keys.greet()
        self.middle.take(self, "mac", greeting.hello)
        try:
            answer = await self.middle.soon(self.answer)
            channel = greeting.finish(answer)
        except (NoiseError, TimeoutError, asyncio.CancelledError) as exc:
            self.end()
            raise Left from exc
        self.phone = PhoneClient(channel, lambda p: self.middle.take(self, "mac", p), self.room)
        self.phone.introduce()
        return self.phone


class Middle:
    def __init__(self, dice: random.Random, share: float) -> None:
        self.dice, self.share = dice, share
        self.wires: list[Wire] = []
        self.kept: deque[tuple[str, bytes]] = deque(maxlen=200)
        self.done: Counter[str] = Counter()
        self.held: dict[tuple[int, str], bytes] = {}

    async def soon(self, work: Awaitable[Any]) -> Any:
        """What was left out never comes, so nobody waits long for it. A busy Mac has all the time it needs."""
        task = asyncio.ensure_future(work)
        try:
            while not (await asyncio.wait({task}, timeout=0.2))[0]:
                if self.done:
                    raise TimeoutError
            return task.result()
        finally:
            task.cancel()

    def take(self, wire: Wire, to: str, packet: bytes) -> None:
        self.kept.append((to, packet))
        for where, way, what in self._trick(wire, to, packet):
            asyncio.get_running_loop().call_soon(where.deliver, way, what)
        if (held := self.held.pop((wire.name, to), None)) is not None and held is not packet:
            asyncio.get_running_loop().call_soon(wire.deliver, to, held)

    def _trick(self, wire: Wire, to: str, packet: bytes) -> list[tuple[Wire, str, bytes]]:
        as_it_is = [(wire, to, packet)]
        if self.dice.random() >= self.share:
            return as_it_is
        trick = self.dice.choice(TRICKS)
        self.done[trick] += 1
        other = "phone" if to == "mac" else "mac"
        if trick == "drop":
            return []
        if trick == "twice":
            return as_it_is * 2
        if trick == "swap":
            self.held[wire.name, to] = packet
            return []
        if trick == "change":
            changed = bytearray(packet)
            changed[self.dice.randrange(len(changed))] ^= 1 << self.dice.randrange(8)
            return [(wire, to, bytes(changed))]
        if trick == "cut":
            return [(wire, to, packet[: self.dice.randrange(len(packet))])]
        if trick == "longer":
            return [(wire, to, packet + self.dice.randbytes(self.dice.randint(1, 40)))]
        if trick == "reflect":
            return [(wire, other, packet), *(as_it_is if self.dice.random() < 0.5 else [])]
        if trick == "old":
            return [(wire, *self.dice.choice(self.kept)), *as_it_is]
        if trick == "delay":
            asyncio.get_running_loop().call_later(self.dice.random() * 0.01, wire.deliver, to, packet)
            return []
        if trick == "mix":
            return [(self.dice.choice(self.wires), to, packet)]
        self.share, everything = 1.0, self.take
        self.take = lambda w, t, p: None if w is wire else everything(w, t, p)  # type: ignore[method-assign]
        return []


async def _one_run(seed: int, app: Any, book: Devices, asked: set[bytes]) -> tuple[int, int]:
    """Two phones that are new and come back once, on four lines with the same middle."""
    dice = random.Random(seed)
    phones = [Keys(decode_key(book.public_key), decode_key(book.invite())) for _ in range(2)]
    middle = Middle(dice, dice.choice((0.0, 0.02, 0.05, 0.2)))
    right = broken = 0

    async def use(name: int) -> None:
        nonlocal right, broken
        wire = Wire(middle, name, app, book)
        middle.wires.append(wire)
        try:
            phone = await wire.connect(phones[name % 2])
            live = await middle.soon(phone.websocket("/live"))
            for step in range(3):
                body = b"%d/%d/%d:" % (seed, name, step) + dice.randbytes(dice.choice((0, 1, 300, 70_000)))
                asked.add(body)
                reply = await middle.soon(phone.request("POST", "/", body=body))
                assert reply.status == 200 and reply.body == body[::-1]
                await live.send_json([seed, name, step])
                assert await middle.soon(live.receive_json()) == [seed, name, step]
                right += 1
        except (Left, TimeoutError):
            broken += 1
            assert middle.done, "Nobody did anything to it"
        finally:
            wire.end()

    await asyncio.gather(use(1), use(2))
    await asyncio.gather(use(3), use(4))
    for phone in phones:
        book.remove(phone.id)
    return right, broken


async def test_only_the_right_data_or_the_end(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level("CRITICAL")
    monkeypatch.setattr("hypergravity_server.devices.update_saved_config", lambda changes: None)
    done: Counter[bytes] = Counter()
    told: Counter[str] = Counter()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.accept"})
            while (message := await receive())["type"] == "websocket.receive":
                told[message["text"]] += 1
                await send(message | {"type": "websocket.send"})
            return
        body = await _body(receive)
        if body is not None:
            done[body] += 1
            await _answer(send, body[::-1])

    book = Devices(load_or_create_config())
    asked: set[bytes] = set()
    right = broken = 0
    for first in range(0, RUNS, 8):
        for one in await asyncio.gather(*(_one_run(first + n, app, book, asked) for n in range(8))):
            right, broken = right + one[0], broken + one[1]
    await book.close(0.2)
    assert book.summary() == []
    # The Mac did only what was asked, and nothing twice.
    assert set(done) <= asked
    assert not [body for body, count in done.items() if count > 1]
    assert not [text for text, count in told.items() if count > 1]
    # Both outcomes really came up, so this looked at something.
    assert right > RUNS and broken > RUNS / 4


@pytest.mark.parametrize("part", range(4))
async def test_a_wire_that_is_cut_at_any_byte(part: int) -> None:
    """Over real sockets: the connection ends after so many bytes, in one direction or the other."""
    seen: list[bytes | None] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        seen.append(await _body(receive))
        await _answer(send, seen[-1] or b"")

    async with serving(app) as mac:
        keys = mac.code()
        await (await mac.phone(keys)).leave()
        body = bytes(range(200))

        async def cut(to_mac: int | None, to_phone: int | None) -> asyncio.Server:
            async def visit(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                far_reader, far_writer = await asyncio.open_connection("127.0.0.1", mac.port)

                async def pump(source: Any, sink: Any, left: int | None) -> None:
                    try:
                        while data := await source.read(4096):
                            data = data if left is None else data[:left]
                            sink.write(data)
                            left = None if left is None else left - len(data)
                            if left == 0:
                                break
                    except OSError:
                        pass
                    for one in (writer, far_writer):
                        one.close()

                await asyncio.gather(pump(reader, far_writer, to_mac), pump(far_reader, writer, to_phone))

            return await asyncio.start_server(visit, "127.0.0.1", 0)

        for count in range(1 + part, 560, 12):
            for limits in ((count, None), (None, count)):
                server = await cut(*limits)
                try:
                    phone = await DoorPhone.connect(keys, server.sockets[0].getsockname()[1])
                    assert (await asyncio.wait_for(phone.request("PUT", "/", body=body), 1)).body == body
                    await phone.leave()
                except (Left, EOFError, OSError):
                    pass
                server.close()
        assert set(seen) <= {body, None} and body in seen


# ---------------------------------------------------------------------------
# Keeping the phone out
# ---------------------------------------------------------------------------


async def _how_long(work: Callable[[], Any], count: int = 30) -> float:
    """The slowest of some requests, in seconds."""
    slowest = 0.0
    for _ in range(count):
        began = time.perf_counter()
        await asyncio.wait_for(work(), 5)
        slowest = max(slowest, time.perf_counter() - began)
        await asyncio.sleep(0.005)
    return slowest


@pytest.mark.parametrize("crowd_address", ["192.168.1.66", "many", "192.168.1.20"])
@pytest.mark.parametrize("what", ["greetings", "a greeting of a gigabyte", "silence", "byte by byte", "real greetings"])
async def test_the_phone_gets_through_all_of_it(
    what: str, crowd_address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sixty connections that start again as soon as they end, from one address, from many, or
    from the one that the phone has as well."""
    from_phone: set[int] = set()
    socket_type = door_module._Socket

    def with_address(writer: asyncio.StreamWriter) -> Any:
        line, port = socket_type(writer), writer.get_extra_info("peername")[1]
        many = f"192.168.1.{100 + port % 100}"
        line.address = "192.168.1.20" if port in from_phone else many if crowd_address == "many" else crowd_address
        return line

    monkeypatch.setattr(door_module, "_Socket", with_address)
    async with serving(echo) as mac:
        keys = mac.code()
        phone = await mac.phone(keys)
        hello = HELLO_SIZE.to_bytes(2)
        stopped = False

        async def attack(number: int) -> None:
            dice = random.Random(number)
            while not stopped:
                writer = None
                try:
                    reader, writer = await asyncio.open_connection("127.0.0.1", mac.port)
                    # Ends with a reset, so that this Mac does not run out of ports for a while.
                    writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    if what == "greetings":
                        writer.write(hello + b"HG3" + dice.randbytes(112))
                    elif what == "real greetings":
                        # Somebody who recorded one, or who has a photo of a used code.
                        writer.write(hello + recorded)
                    elif what == "byte by byte":
                        writer.write(hello)
                        for one in recorded:
                            writer.write(bytes([one]))
                            await asyncio.sleep(0.02)
                    elif what == "silence":
                        await asyncio.sleep(0.5)
                    else:
                        while True:
                            writer.write(b"\xff\xff" + bytes(1 << 20))
                            await writer.drain()
                    await reader.read(200)
                except OSError:
                    pass
                finally:
                    if writer is not None:
                        writer.close()

        recorded = keys.greet().hello
        crowd = [asyncio.create_task(attack(number)) for number in range(60)]
        await asyncio.sleep(0.1)

        async def use() -> None:
            assert (await phone.request("PUT", "/", body=b"x")).body == b"x"

        async def come_back() -> None:
            sock = socket.socket()
            sock.setblocking(False)
            sock.bind(("127.0.0.1", 0))
            from_phone.add(sock.getsockname()[1])
            await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", mac.port))
            again = await DoorPhone.connect(keys, mac.port, sock=sock)
            assert (await again.request("PUT", "/", body=b"x")).body == b"x"
            await again.leave()

        try:
            assert await _how_long(use) < 1.0
            assert await _how_long(come_back) < 2.0
        finally:
            stopped = True
            for one in crowd:
                one.cancel()
            await asyncio.gather(*crowd, return_exceptions=True)
        await _until(lambda: not mac.door._waiting)
        assert len(mac.book.summary()) == 1


async def test_a_phone_that_only_writes_and_never_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("hypergravity_server.channel.MAX_UNREAD", 1 << 20)
    async with serving(echo) as mac:
        good, bad = await mac.phone(), await mac.phone()
        # Nothing is read any more on this side, and it asks for an answer again and again.
        bad._reading.cancel()  # type: ignore[attr-defined]
        bad.writer.transport.pause_reading()  # type: ignore[attr-defined]
        began = time.monotonic()
        while len([row for row in mac.book.summary() if row["connected"]]) == 2:
            assert time.monotonic() - began < 20
            for _ in range(2000):
                bad.put(b"P", 0)
            await asyncio.sleep(0)
        assert (await good.request("PUT", "/", body=b"x")).body == b"x"
        mac.phones.remove(bad)  # It never hears that it has left.
        bad.writer.transport.abort()  # type: ignore[attr-defined]
