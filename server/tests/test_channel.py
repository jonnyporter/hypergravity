"""The channel over real sockets: requests, streams and sessions, and everything that goes wrong."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import struct
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server import channel as channel_module
from hypergravity_server import door as door_module
from hypergravity_server.before import Before
from hypergravity_server.channel import BUSY, CHUNK, FRAME, MAX_STREAMS, WINDOW
from hypergravity_server.config import ServerConfig, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.devices import HELLO_SIZE, Devices
from hypergravity_server.door import MAX_WAITING, Door
from hypergravity_server.files import finding
from hypergravity_server.main import create_app
from tests.phone import DoorPhone, Keys, Left, Refused


def free_socket() -> socket.socket:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    return listener


class Mac:
    """A door on a free port, with whatever app is behind it."""

    def __init__(self, app: Any) -> None:
        self.config = load_or_create_config()
        self.book = Devices(self.config)
        self.door = Door(app, self.book, Before(self.config))
        self.listener = free_socket()
        self.port: int = self.listener.getsockname()[1]
        self.phones: list[DoorPhone] = []

    def code(self) -> Keys:
        from hypergravity_server.config import decode_key

        return Keys(decode_key(self.book.public_key), decode_key(self.book.invite()))

    async def phone(self, keys: Keys | None = None, **about: Any) -> DoorPhone:
        phone = await DoorPhone.connect(keys or self.code(), self.port, **about)
        self.phones.append(phone)
        return phone


@asynccontextmanager
async def serving(app: Any) -> AsyncIterator[Mac]:
    mac = Mac(app)
    await mac.door.open(mac.listener)
    try:
        yield mac
    finally:
        for phone in mac.phones:
            await phone.leave()
        mac.door.close()
        await mac.book.close(0.2)


async def _until(check: Callable[[], Any], seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "Took too long"
        await asyncio.sleep(0.005)


async def _body(receive: Callable[[], Awaitable[Any]]) -> bytes | None:
    """The whole body, or `None` when the other side left before its end."""
    parts = []
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        parts.append(message["body"])
        if not message["more_body"]:
            return b"".join(parts)


async def _answer(send: Any, body: bytes = b"", *, more: bool = False, status: int = 200) -> None:
    await send({"type": "http.response.start", "status": status, "headers": [(b"x-kind", b"test")]})
    await send({"type": "http.response.body", "body": body, "more_body": more})


async def echo(scope: Any, receive: Any, send: Any) -> None:
    if scope["type"] == "http":
        await _answer(send, await _body(receive) or b"")
        return
    assert (await receive())["type"] == "websocket.connect"
    await send({"type": "websocket.accept"})
    while (message := await receive())["type"] == "websocket.receive":
        await send({"type": "websocket.send", "text": message["text"]})


# ---------------------------------------------------------------------------
# The helper itself behind the door
# ---------------------------------------------------------------------------


@asynccontextmanager
async def helper(tmp_path: Path) -> AsyncIterator[Any]:
    """The whole helper, the way `hypergravity-server` starts it, but without the network."""
    config = load_or_create_config()
    listener = free_socket()
    app = create_app(
        config=config, db=Database(tmp_path / "db"), enable_mdns=False, enable_wormhole=False, network=listener
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://mac", headers={"Authorization": f"Bearer {config.token}"}
        ) as mac:
            yield app, mac, listener.getsockname()[1]


async def _pair(mac: httpx.AsyncClient) -> Keys:
    answer = await mac.post("/api/pairing")
    assert answer.headers["cache-control"] == "no-store"
    return Keys.from_code(answer.json()["pairing_uri"])


async def test_shutdown_with_two_sockets_and_a_directory_refresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()

    async def waiting(*args: str) -> None:
        started.set()
        await asyncio.Event().wait()

    project = tmp_path / "project"
    project.mkdir()
    (project / "note.txt").write_text("hello")
    async with asyncio.timeout(10):
        async with helper(tmp_path) as (app, mac, port):
            phone = await DoorPhone.connect(await _pair(mac), port)
            made = await phone.request("POST", "/api/sessions", json={"workspace_path": str(project)})
            session = made.json()["id"]
            chat = await phone.websocket(f"/ws/sessions/{session}")
            watch = await phone.websocket("/ws/files")
            valid = {"session": session, "path": "note.txt", "version": "old"}
            await watch.send_json({"watch": [None, {**valid, "session": []}, valid]})
            assert (await watch.receive_json())["path"] == "note.txt"
            path = f"/api/files/names?session={session}"
            assert (await phone.get(path)).status == 200
            listing, = app.state.finder._listings.values()
            listing.at -= 60
            monkeypatch.setattr(finding, "listed", waiting)
            assert (await phone.get(path)).status == 200
            await started.wait()
            pending = listing.under_way
            assert pending and not pending.done()
        for stream in (chat, watch):
            with pytest.raises(Left):
                await stream.receive_json()
        await phone.leave()
        assert not app.state.live_sockets and not app.state.devices._tasks
        assert not app.state.files._watched and app.state.files._watcher._queue is None
        assert pending.done()


async def test_a_phone_uses_the_helper(tmp_path: Path) -> None:
    async with helper(tmp_path) as (_, mac, port):
        phone = await DoorPhone.connect(await _pair(mac), port, name="Mine")
        assert (await phone.get("/health")).json()["status"] == "ok"
        assert (await phone.get("/api/status")).status == 200
        made = await phone.request("POST", "/api/sessions", json={"title": "Fr\u00fchling"})
        session = made.json()["id"]
        assert session in (await phone.get(f"/api/sessions/{session}")).body.decode()
        assert (await phone.get("/api/nothing?a=%20b")).status == 404

        live = await phone.websocket(f"/ws/sessions/{session}")
        await live.send_json({"type": "ping"})
        assert await live.receive_json() == {"type": "pong"}
        with pytest.raises(Left, match="4404"):
            await phone.websocket("/ws/sessions/unknown")

        (row,) = (await mac.get("/api/devices")).json()["devices"]
        assert row["name"] == "Mine" and row["connected"]
        await phone.leave()


async def test_a_phone_cannot_do_what_only_the_mac_may(tmp_path: Path) -> None:
    async with helper(tmp_path) as (_, mac, port):
        phone = await DoorPhone.connect(await _pair(mac), port)
        for method, path in [
            ("GET", "/api/pairing"), ("POST", "/api/pairing"), ("POST", "/api/pairing/rotate"),
            ("GET", "/api/devices"), ("DELETE", f"/api/devices/{row_id(phone)}"), ("GET", "/api/settings"),
            ("DELETE", "/api/pairing"),
        ]:
            assert (await phone.request(method, path)).status == 403, path
        await phone.leave()


def row_id(_: DoorPhone) -> str:
    return "0" * 16


async def test_a_phone_takes_itself_off_the_list(tmp_path: Path) -> None:
    async with helper(tmp_path) as (_, mac, port):
        keys = await _pair(mac)
        phone, stays = await DoorPhone.connect(keys, port), await DoorPhone.connect(await _pair(mac), port)
        with pytest.raises(Left):
            await phone.request("DELETE", "/api/devices/me")
        with pytest.raises(Refused):
            await DoorPhone.connect(keys, port)
        assert len((await mac.get("/api/devices")).json()["devices"]) == 1
        assert (await stays.get("/health")).status == 200
        assert (await mac.delete("/api/devices/me")).status_code == 404
        await stays.leave()


async def test_codes_end_with_the_window_that_shows_them(tmp_path: Path) -> None:
    async with helper(tmp_path) as (_, mac, port):
        keys = await _pair(mac)
        assert (await mac.delete("/api/pairing")).json() == {"status": "forgotten"}
        with pytest.raises(Refused):
            await DoorPhone.connect(keys, port)
        phone = await DoorPhone.connect(await _pair(mac), port)
        assert (await phone.get("/health")).status == 200
        assert (await mac.delete("/api/pairing")).status_code == 200
        assert (await phone.get("/health")).status == 200
        await phone.leave()


async def test_removing_a_phone_ends_it_at_once(tmp_path: Path) -> None:
    async with helper(tmp_path) as (_, mac, port):
        keys = await _pair(mac)
        phone, stays = await DoorPhone.connect(keys, port), await DoorPhone.connect(await _pair(mac), port)
        session = (await phone.request("POST", "/api/sessions", json={})).json()["id"]
        live = await phone.websocket(f"/ws/sessions/{session}")
        started = time.monotonic()
        assert (await mac.delete(f"/api/devices/{keys.id}")).json() == {"status": "removed"}
        with pytest.raises(Left):
            await live.receive_json()
        assert time.monotonic() - started < 0.5
        with pytest.raises(Refused):
            await DoorPhone.connect(keys, port)
        assert (await mac.delete(f"/api/devices/{keys.id}")).status_code == 404
        assert (await stays.get("/health")).status == 200
        await stays.leave()


async def test_starting_over_ends_every_phone(tmp_path: Path) -> None:
    async with helper(tmp_path) as (app, mac, port):
        keys, unused = await _pair(mac), await _pair(mac)
        phone = await DoorPhone.connect(keys, port)
        assert (await mac.post("/api/pairing/rotate")).status_code == 200
        await asyncio.wait_for(phone.ended.wait(), 1)
        mac.headers["Authorization"] = f"Bearer {app.state.config.token}"
        for old in (keys, unused):
            # The Mac has a new key, so it does not even answer.
            with pytest.raises(EOFError):
                await DoorPhone.connect(old, port)
        assert (await mac.get("/api/devices")).json()["devices"] == []


async def test_a_pairing_code_holds_everything_and_the_places_no_secret(tmp_path: Path) -> None:
    async with helper(tmp_path) as (app, mac, _):
        config: ServerConfig = app.state.config
        places = (await mac.get("/api/pairing")).text
        code = (await mac.post("/api/pairing")).json()
        for secret in (config.token, config.mac_key, config.wormhole_host_secret):
            assert secret not in places and secret not in code["pairing_uri"]
        assert config.wormhole_client_proof not in places and "invite" not in places
        assert code["seconds"] == 600
        assert (await mac.get("/api/pairing/qr.png")).status_code in (404, 405)


# ---------------------------------------------------------------------------
# One connection, many things at once
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, WINDOW, 3 * WINDOW + 7])
async def test_bodies_of_every_size(size: int) -> None:
    async with serving(echo) as mac:
        phone = await mac.phone()
        body = bytes(range(256)) * (size // 256 + 1)
        assert (await phone.request("PUT", "/", body=body[:size])).body == body[:size]


async def test_a_request_without_a_body_and_its_scope() -> None:
    seen = {}

    async def app(scope: Any, receive: Any, send: Any) -> None:
        seen.update(scope)
        assert await receive() == {"type": "http.request", "body": b"", "more_body": False}
        await _answer(send)

    async with serving(app) as mac:
        keys = mac.code()
        phone = await mac.phone(keys)
        stream = await phone.start("get", "/a%20b/c%2Fd?x=1&y=%C3%A4", headers={"X-Some": "th\u00efng"})
        assert await stream.head() == (200, {"x-kind": "test"})
    assert (seen["method"], seen["path"], seen["raw_path"], seen["query_string"]) == (
        "GET", "/a b/c/d", b"/a%20b/c%2Fd", b"x=1&y=%C3%A4",
    )
    assert seen["headers"] == [(b"x-some", "th\u00efng".encode("latin-1"))]
    assert seen["phone"] == keys.id and seen["client"] == ("127.0.0.1", 0)


async def test_the_first_part_of_an_answer_comes_before_the_last() -> None:
    go_on = asyncio.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await _answer(send, b"first", more=True)
        await go_on.wait()
        await send({"type": "http.response.body", "body": b"", "more_body": True})
        await send({"type": "http.response.body", "body": b"last"})

    async with serving(app) as mac:
        phone = await mac.phone()
        stream = await phone.start("GET", "/")
        await stream.head()
        parts = stream.body()
        assert await asyncio.wait_for(anext(parts), 1) == b"first"
        go_on.set()
        assert [part async for part in parts] == [b"last"]


async def test_many_at_once() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        body = await _body(receive)
        await asyncio.sleep(0.02)
        await _answer(send, scope["path"].encode() + (body or b""))

    async with serving(app) as mac:
        phone = await mac.phone()
        started = time.monotonic()
        replies = await asyncio.gather(*(
            phone.request("POST", f"/{n}", body=b"-%d" % n * n) for n in range(MAX_STREAMS)
        ))
        assert [r.body for r in replies] == [b"/%d" % n + b"-%d" % n * n for n in range(MAX_STREAMS)]
        assert time.monotonic() - started < 1.5


async def test_one_that_stands_still_does_not_hold_up_the_others() -> None:
    """A download that nobody reads, and an upload that nobody takes, on the same connection."""
    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["path"] == "/endless":
            await _answer(send, bytes(4 * WINDOW))
        elif scope["path"] == "/deaf":
            await asyncio.sleep(3600)
        else:
            await echo(scope, receive, send)

    async with serving(app) as mac:
        phone = await mac.phone()
        download = await phone.start("GET", "/endless")
        await download.head()
        upload = asyncio.create_task(phone.start("PUT", "/deaf", body=bytes(4 * WINDOW)))
        await _until(lambda: phone.streams[phone.last].may_send < FRAME + CHUNK)
        for _ in range(20):
            assert (await asyncio.wait_for(phone.request("PUT", "/", body=b"hello"), 1)).body == b"hello"
        phone.put(b"P", 0)
        await _until(lambda: phone.pongs == 1)
        # Not more than was allowed is on its way.
        assert sum(len(data) for _, data in download.frames._queue) <= WINDOW  # type: ignore[attr-defined]
        assert not upload.done()
        upload.cancel()


async def test_texts_of_a_session_of_every_size() -> None:
    async with serving(echo) as mac:
        phone = await mac.phone()
        live = await phone.websocket("/")
        for text in ["", "\u00e4\u20ac\U0001f600" * 40_000, "x" * (3 * WINDOW)]:
            await live.send_json(text)
            assert await live.receive_json() == text


async def test_texts_wait_with_the_phone_and_not_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """An app that takes nothing, or little, while the phone has much to say."""
    streams: list[Any] = []
    may_read = asyncio.Event()
    put = channel_module._Session._put

    def seen(self: Any, message: Any, size: int = 0) -> None:
        streams.append(self)
        put(self, message, size)

    monkeypatch.setattr(channel_module._Session, "_put", seen)

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        await send({"type": "websocket.accept"})
        await may_read.wait()
        for number in range(400):
            text = (await receive())["text"]
            assert json.loads(text)[0] == number
            waiting = sum(size for _, size in streams[0]._inbox) + len(streams[0]._text)
            assert waiting <= WINDOW + 2_010_000
            await asyncio.sleep(0)
        await send({"type": "websocket.send", "text": '"all"'})

    async with serving(app) as mac:
        phone = await mac.phone()
        live = await phone.websocket("/")

        async def speak() -> None:
            for number in range(400):
                await live.send_json([number, "a" * (2_000_000 if number % 50 == 49 else 3_000)])

        speaking = asyncio.create_task(speak())
        await asyncio.sleep(0.2)
        assert not speaking.done()
        assert live.may_send < FRAME + CHUNK and sum(size for _, size in streams[0]._inbox) <= WINDOW
        may_read.set()
        assert await asyncio.wait_for(live.receive_json(), 10) == "all"
        await speaking


async def test_the_mac_closes_a_session_with_a_reason() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        await send({"type": "websocket.accept"})
        await send({"type": "websocket.close", "code": 4401})

    async with serving(app) as mac:
        live = await (await mac.phone()).websocket("/")
        with pytest.raises(Left, match="4401"):
            await live.receive_json()


async def test_a_reason_is_cut_between_two_letters() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        await send({"type": "websocket.close", "code": 4000, "reason": "\u20ac" * 100})

    async with serving(app) as mac:
        stream = (await mac.phone()).open(b"W", b"/")
        kind, data = await stream.frames.get()
        assert kind == b"X" and set(data[2:].decode()) == {"\u20ac"}


async def test_a_crowd_of_small_texts_waits_with_the_phone_too() -> None:
    may_read = asyncio.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        await send({"type": "websocket.accept"})
        await may_read.wait()
        for number in range(20_000):
            assert (await receive())["text"] == str(number)
        await send({"type": "websocket.send", "text": "true"})

    async with serving(app) as mac:
        phone = await mac.phone()
        live = await phone.websocket("/")

        async def speak() -> None:
            for number in range(20_000):
                await live.send_json(number)

        speaking = asyncio.create_task(speak())
        await _until(lambda: live.may_send < FRAME + 5)
        phone.put(b"P", 0)
        await _until(lambda: phone.pongs)
        ((there,),) = mac.book._here.values()
        assert 3000 < len(there.streams[1]._inbox) <= WINDOW // FRAME  # type: ignore[attr-defined]
        assert not speaking.done()
        may_read.set()
        assert await asyncio.wait_for(live.receive_json(), 10) is True
        await speaking


# ---------------------------------------------------------------------------
# What breaks off
# ---------------------------------------------------------------------------


async def test_an_app_that_does_not_stop_holds_up_nobody() -> None:
    is_stubborn = True

    async def app(scope: Any, receive: Any, send: Any) -> None:
        while is_stubborn:
            with suppress(asyncio.CancelledError):
                await asyncio.sleep(3600)

    async with serving(app) as mac:
        (await mac.phone()).open(b"H", _head())
        await _until(lambda: mac.book._tasks)
        started = time.monotonic()
        await mac.book.close(0.1)
        assert time.monotonic() - started < 1
        is_stubborn = False
        for task in list(mac.book._tasks):
            task.cancel()


@pytest.mark.parametrize("how", ["leaves", "cancels"])
async def test_what_a_phone_asked_for_is_finished_without_it(how: str) -> None:
    """A Git step must not stop in its middle because somebody locks their phone."""
    began, done = asyncio.Event(), asyncio.Event()
    after: list[str] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        assert await _body(receive) == b"land it"
        began.set()
        await asyncio.sleep(0.1)
        done.set()
        assert (await receive())["type"] == "http.disconnect"
        with pytest.raises(OSError):
            await _answer(send)
        after.append("ended")

    async with serving(app) as mac:
        phone = await mac.phone()
        stream = await phone.start("POST", "/", body=b"land it")
        await began.wait()
        if how == "leaves":
            phone.writer.transport.abort()
        else:
            stream.close()
        await asyncio.wait_for(done.wait(), 1)
        await _until(lambda: after == ["ended"])


async def test_half_an_upload_never_looks_whole() -> None:
    seen: list[Any] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        seen.append(await _body(receive))

    async with serving(app) as mac:
        for how in ("line", "stream"):
            phone = await mac.phone()
            stream = phone.open(b"H", json.dumps({"method": "PUT", "path": "/", "body": True}).encode())
            phone.put(b"D", stream.number, b"half")
            await asyncio.sleep(0.02)
            if how == "line":
                phone.writer.transport.abort()
            else:
                stream.close()
            await _until(lambda: seen)
            assert seen.pop() is None


async def test_a_request_error_does_not_repeat_the_input(caplog: pytest.LogCaptureFixture) -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        raise ValueError(await _body(receive))

    async with serving(app) as mac:
        phone = await mac.phone()
        with pytest.raises(Left):
            await phone.request("POST", "/", body=b"private-input")
    assert "ValueError in channel.py:" in caplog.text and "private-input" not in caplog.text


@pytest.mark.parametrize("how", ["raises", "returns", "is not there"])
async def test_half_an_answer_never_looks_whole(how: str, caplog: pytest.LogCaptureFixture) -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        if how == "is not there":
            return
        await _answer(send, b"half", more=True)
        if how == "raises":
            raise RuntimeError("Broke in the middle")

    caplog.set_level(logging.CRITICAL)
    async with serving(app) as mac:
        phone = await mac.phone()
        stream = await phone.start("GET", "/")
        with pytest.raises(Left):
            await stream.head()
            async for part in stream.body():
                assert part == b"half"


async def test_a_phone_that_is_gone_in_the_middle_of_an_answer(caplog: pytest.LogCaptureFixture) -> None:
    """The app hears that nobody is there, as from any web server, and nothing else. So a session
    goes on for the others who look at it."""
    ends: list[type[BaseException]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        try:
            while True:
                await send({"type": "http.response.body", "body": b"more", "more_body": True})
                await asyncio.sleep(0)
        except Exception as exc:
            ends.append(type(exc))
            raise

    async with serving(app) as mac:
        for _ in range(20):
            phone = await mac.phone()
            await phone.start("GET", "/")
            await asyncio.sleep(0.002)
            sock = phone.writer.get_extra_info("socket")
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            phone.writer.transport.abort()
        await _until(lambda: len(ends) == 20)
    assert set(ends) == {channel_module.PhoneLeft}
    assert not caplog.records


async def test_a_task_that_is_cancelled_in_the_middle_of_an_answer() -> None:
    """The packets go on being counted right, so everything else on the line lives on."""
    tasks: list[asyncio.Task[None]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["path"] != "/":
            return await echo(scope, receive, send)
        tasks.append(asyncio.create_task(_answer(send, bytes(4 * WINDOW))))
        with pytest.raises(asyncio.CancelledError):
            await tasks[0]

    async with serving(app) as mac:
        phone = await mac.phone()
        stream = await phone.start("GET", "/")
        await stream.head()
        await asyncio.sleep(0.05)
        tasks[0].cancel()
        with pytest.raises(Left):
            async for _ in stream.body():
                pass
        assert (await phone.request("PUT", "/x", body=b"goes on")).body == b"goes on"


async def test_a_phone_that_says_nothing_any_more_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel_module, "QUIET_SECONDS", 0.3)
    async with serving(echo) as mac:
        phone = await mac.phone()
        for _ in range(5):
            await asyncio.sleep(0.15)
            phone.put(b"P", 0)
        assert mac.book.summary()[0]["connected"]
        started = time.monotonic()
        await asyncio.wait_for(phone.ended.wait(), 2)
        assert 0.1 < time.monotonic() - started < 1.0
        assert not mac.book.summary()[0]["connected"]


# ---------------------------------------------------------------------------
# What must not be
# ---------------------------------------------------------------------------


def _head(**about: Any) -> bytes:
    return json.dumps({"method": "GET", "path": "/", **about}).encode()


@pytest.mark.parametrize("frames", [
    [(b"?", 1, b"")],
    [(b"D", 1, b"no such stream")],
    [(b"H", 0, _head())],
    [(b"H", 1, _head()), (b"H", 1, _head())],
    [(b"H", 2, _head()), (b"H", 1, _head())],
    [(b"H", 1, _head()), (b"D", 1, b"it said there is no body")],
    [(b"H", 1, _head(body=True)), (b"T", 1, b"")],
    [(b"H", 1, _head(body=True))] + [(b"D", 1, bytes(CHUNK))] * (WINDOW // CHUNK + 2),
    [(b"H", 1, _head(body=True))] + [(b"D", 1, b"")] * (WINDOW // FRAME + 1),
    [(b"H", 1, b"no json")], [(b"H", 1, b"[]")], [(b"H", 1, _head(path="no slash"))],
    [(b"H", 1, _head(headers={"a": "\u20ac"}))], [(b"H", 1, _head(headers=[1]))],
    [(b"H", 1, b"[" * 60_000)],
    [(b"W", 1, b"/\xff")],
    [(b"W", 1, b"/"), (b"D", 1, b"")],
    [(b"W", 1, b"/"), (b"T", 1, b"\xff")],
    [(b"N", 0, b"{}")],
], ids=lambda frames: "-".join(f"{kind.decode()}{number}" for kind, number, _ in frames[:3]))
async def test_what_no_phone_would_send_ends_the_line(frames: Any, caplog: pytest.LogCaptureFixture) -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await asyncio.sleep(3600)

    caplog.set_level(logging.CRITICAL)
    async with serving(app) as mac:
        phone, other = await mac.phone(), await mac.phone()
        for kind, number, data in frames:
            phone.put(kind, number, data)
        await asyncio.wait_for(phone.ended.wait(), 1)
        other.put(b"P", 0)
        await _until(lambda: other.pongs == 1)
        await _until(lambda: [row["connected"] for row in mac.book.summary()].count(True) == 1)


async def test_frames_that_crossed_the_end_of_a_stream_are_fine() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await _answer(send, b"no need for the rest", status=413)

    async with serving(app) as mac:
        phone = await mac.phone()
        stream = phone.open(b"H", _head(method="PUT", body=True))
        assert (await stream.head())[0] == 413
        assert [part async for part in stream.body()] == [b"no need for the rest"]
        for frame in [(b"D", b"rest"), (b"E", b""), (b"X", b"\3\xe8"), (b"G", bytes(4))]:
            phone.put(frame[0], stream.number, frame[1])
        assert (await phone.get("/")).status == 413


async def test_more_streams_than_there_are_places() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["path"] == "/wait":
            await receive()
            await receive()
        else:
            await _answer(send)

    async with serving(app) as mac:
        phone = await mac.phone()
        waiting = [await phone.start("GET", "/wait") for _ in range(MAX_STREAMS)]
        one_more = await phone.start("GET", "/")
        with pytest.raises(Left, match=str(BUSY)):
            await one_more.head()
        waiting[3].close()
        assert (await phone.get("/")).status == 200


# ---------------------------------------------------------------------------
# Strangers at the door
# ---------------------------------------------------------------------------


async def _ask(port: int, data: bytes, *, end: bool = False) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(data)
    if end:
        writer.write_eof()
    try:
        return await asyncio.wait_for(reader.read(), 3)
    except ConnectionError:
        return b"reset"
    finally:
        writer.close()


async def test_a_stranger_hears_nothing() -> None:
    async with serving(echo) as mac:
        size = HELLO_SIZE.to_bytes(2)
        for hello in (bytes(HELLO_SIZE), b"HG3" + bytes(112), b"HG2" + mac.code().greet().hello[3:],
                      Keys(bytes([9]) + bytes(31), bytes(32)).greet().hello):
            assert await _ask(mac.port, size + hello) in (b"", b"reset")
        # Whoever knows the Mac, but is no phone of it, gets the one byte that says so.
        stranger = Keys(mac.code().mac, bytes(32))
        assert await _ask(mac.port, size + stranger.greet().hello) == b"\0\1\0"


async def test_who_was_sent_away_takes_no_place_any_more() -> None:
    async with serving(echo) as mac:
        reader, writer = await asyncio.open_connection("127.0.0.1", mac.port)
        hello = Keys(mac.code().mac, bytes(32)).greet().hello
        writer.write(len(hello).to_bytes(2) + hello)
        assert await reader.readexactly(3) == b"\0\1\0"
        await _until(lambda: not mac.door._waiting, 0.5)
        writer.close()


async def test_who_says_hello_and_no_more_has_to_go(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel_module.Phone.__init__, "__kwdefaults__", {"greeting": 0.2})
    async with serving(echo) as mac:
        for start in (b"", b"\0", HELLO_SIZE.to_bytes(2) + b"HG3", b"hello " + mac.code().greet().hello):
            began = time.monotonic()
            await _ask(mac.port, start)
            assert time.monotonic() - began < 1
        keys = mac.code()
        hello = keys.greet().hello
        answer = await _ask(mac.port, HELLO_SIZE.to_bytes(2) + hello)
        assert len(answer) == 82 and mac.book.summary() == []


async def test_an_introduction_that_is_none_ends_the_line(caplog: pytest.LogCaptureFixture) -> None:
    async with serving(echo) as mac:
        for frame in (b"H\0\0\0\1" + _head(), b"N\0\0\0\0[]", b"N\0\0\0\0", b"N\0\0\0\0" + b'{"name":"' + b"x" * 1100 + b'"}', b""):
            keys = mac.code()
            greeting = keys.greet()
            reader, writer = await asyncio.open_connection("127.0.0.1", mac.port)
            writer.write(HELLO_SIZE.to_bytes(2) + greeting.hello)
            channel = greeting.finish((await reader.readexactly(82))[2:])
            packet = channel.seal(frame)
            writer.write(len(packet).to_bytes(2) + packet)
            with pytest.raises((EOFError, ConnectionError)):
                await asyncio.wait_for(reader.readexactly(1), 1)
            writer.close()
        assert mac.book.summary() == []
    assert not caplog.records


async def test_silent_strangers_do_not_lock_the_phone_out() -> None:
    async with serving(echo) as mac:
        keys = mac.code()
        await mac.phone(keys)
        strangers = []
        for _ in range(500):
            strangers.append(await asyncio.open_connection("127.0.0.1", mac.port))
        await _until(lambda: len(mac.door._waiting) <= MAX_WAITING)
        for _ in range(20):
            phone = await asyncio.wait_for(mac.phone(keys), 1)
            assert (await phone.request("PUT", "/", body=b"x")).body == b"x"
        for _, writer in strangers:
            writer.close()


def test_places_at_the_door_are_shared_fairly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whoever has many addresses in the Wi-Fi does not push out a phone in a private network."""
    monkeypatch.setattr(door_module, "MAX_WAITING", 20)

    class Waiting:
        def __init__(self, address: str, has_greeted: bool) -> None:
            self.address, self.has_greeted, self.ended = address, has_greeted, False

        def end(self) -> None:
            self.ended = True

    door = Door(echo, None, None)  # type: ignore[arg-type]

    def come(address: str, has_greeted: bool = False) -> Waiting:
        visitor = Waiting(address, has_greeted)
        door._waiting.append(visitor)  # type: ignore[arg-type]
        door._keep_few(visitor)  # type: ignore[arg-type]
        return visitor

    far = come("100.100.1.1")
    greeted = come("192.168.1.100", has_greeted=True)
    near = come("192.168.1.2")
    crowd = [come(f"192.168.1.{100 + n % 5}") for n in range(400)]
    assert not far.ended and not near.ended
    assert sum(not one.ended for one in crowd) == 19
    many = [come(f"10.0.{n // 250}.{n % 250}") for n in range(1000)]
    assert not far.ended and sum(not one.ended for one in many) == 20
    # Not even somebody with the same address pushes out a phone whose greeting was right.
    assert not greeted.ended


async def test_http_non_ascii_path_and_query_keep_phone_alive() -> None:
    seen: dict[str, Any] = {}

    async def app(scope: Any, receive: Any, send: Any) -> None:
        seen.update(scope)
        await _answer(send, b"ok")

    async with serving(app) as mac:
        phone = await mac.phone()
        reply = await phone.request("GET", "/caf\u00e9?q=\u65e5\u672c\u8a9e")
        assert reply.status == 200 and reply.body == b"ok"
        assert seen["path"] == "/caf\u00e9"
        assert seen["raw_path"] == "/caf\u00e9".encode("utf-8")
        assert seen["query_string"] == "q=\u65e5\u672c\u8a9e".encode("utf-8")
        # Channel remains healthy for subsequent requests.
        assert (await phone.request("GET", "/after")).status == 200


async def test_unencodable_surrogate_path_or_query_closes_only_that_stream() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await _answer(send, b"alive")

    async with serving(app) as mac:
        phone = await mac.phone()
        bad_http_path = phone.open(b"H", b'{"method":"GET","path":"/\\ud800"}')
        with pytest.raises(Left):
            await bad_http_path.head()
        bad_http_query = phone.open(b"H", b'{"method":"GET","path":"/ok?q=\\ud800"}')
        with pytest.raises(Left):
            await bad_http_query.head()
        bad_ws = phone.open(b"W", b'{"path":"/\\ud800"}')
        with pytest.raises(Left):
            await bad_ws.next()
        assert not phone.ended.is_set()
        reply = await phone.request("GET", "/still-here")
        assert reply.status == 200 and reply.body == b"alive"
