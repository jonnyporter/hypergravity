"""The same channel through the relay, which may be slow, gone, or dishonest."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import pytest
import websockets
from websockets.datastructures import Headers
from websockets.http11 import Response

from hypergravity_server import relay as relay_module
from hypergravity_server.channel import WINDOW
from hypergravity_server.config import load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.devices import Devices
from hypergravity_server.main import create_app
from hypergravity_server.pairing import new_pairing_code, pairing_places
from hypergravity_server.relay import Relay
from tests.fake_relay import FakeRelay
from tests.phone import DoorPhone, Keys, Left, Refused, RelayPhone
from tests.test_channel import _answer, _body, _until, echo, free_socket


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(relay_module, "FIRST_PAUSE", 0.02)
    monkeypatch.setattr(relay_module, "LONGEST_PAUSE", 0.2)


class FarMac:
    def __init__(self, app: Any, url: str) -> None:
        self.config = load_or_create_config()
        self.url = url
        self.book = Devices(self.config)
        self.relay = Relay(app, self.book, self.config, url)

    def is_here(self) -> bool:
        return any(row["connected"] for row in self.book.summary())

    def link(self) -> str:
        places = pairing_places(self.config, lan_url="http://192.0.2.1:1", tailscale_url=None, relay_url=self.url)
        return str(new_pairing_code(self.config, self.book, places)["pairing_uri"])


@asynccontextmanager
async def far_mac(app: Any, url: str) -> AsyncIterator[FarMac]:
    mac = FarMac(app, url)
    mac.relay.start()
    try:
        yield mac
    finally:
        await mac.relay.stop()
        await mac.book.close(0.2)


async def test_a_phone_uses_the_helper_from_far_away(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with FakeRelay() as fake:
        monkeypatch.setenv("HYPERGRAVITY_WORMHOLE_URL", fake.url)
        config = load_or_create_config()
        app = create_app(config=config, db=Database(tmp_path / "db"), enable_mdns=False)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://mac", headers={"Authorization": f"Bearer {config.token}"}
            ) as mac:
                await _until(lambda: app.state.relay.connected)
                status = (await mac.get("/api/status")).json()
                assert (status["wormhole_url"], status["wormhole_connected"]) == (fake.url, True)
                link = (await mac.post("/api/pairing")).json()["pairing_uri"]
                phone = await RelayPhone.connect(link, name="Far")
                session = (await phone.request("POST", "/api/sessions", json={"title": "Very private"})).json()["id"]
                live = await phone.websocket(f"/ws/sessions/{session}")
                await live.send_json({"type": "ping"})
                assert await live.receive_json() == {"type": "pong"}
                assert (await phone.request("POST", "/api/pairing")).status == 403
                (row,) = (await mac.get("/api/devices")).json()["devices"]
                assert (row["name"], row["route"]) == ("Far", "relay")

                await mac.delete(f"/api/devices/{row['id']}")
                await asyncio.wait_for(phone.ended.wait(), 1)
                with pytest.raises(Refused):
                    await RelayPhone.connect(link)

        # The relay has seen packets of the channel and nothing that can be read.
        assert fake.seen
        for _, text in fake.seen:
            packet = base64.b64decode(text, validate=True)
            for word in (b"Very private", b"Far", b"sessions", b"{", session.encode()):
                assert word not in packet or len(word) == 1


@pytest.mark.parametrize("through_relay", [False, True], ids=["home", "relay"])
async def test_open_files_on_a_phone(tmp_path: Path, through_relay: bool) -> None:
    project = tmp_path / "project"
    project.mkdir()
    text = project / "open.txt"
    text.write_text("one\n")
    (project / ".env").write_text("API_KEY=only-on-the-phone\n")
    (tmp_path / "elsewhere.txt").write_text("outside\n")
    async with FakeRelay() as fake, asyncio.timeout(15):
        config = load_or_create_config()
        config.wormhole_url = fake.url
        listener = free_socket()
        app = create_app(config=config, enable_mdns=False, enable_wormhole=True, network=listener)
        async with app.router.lifespan_context(app):
            book, files = app.state.devices, app.state.files
            await _until(lambda: app.state.relay.connected)
            places = pairing_places(config, lan_url="http://192.0.2.1:1", tailscale_url=None, relay_url=fake.url)
            link = new_pairing_code(config, book, places)["pairing_uri"]
            keys = Keys.from_code(link)
            phone: DoorPhone | RelayPhone
            if through_relay:
                phone = await RelayPhone.connect(link, keys=keys)
            else:
                phone = await DoorPhone.connect(keys, listener.getsockname()[1])

            made = await phone.request("POST", "/api/sessions", json={"workspace_path": str(project)})
            session = made.json()["id"]
            where = f"?session={session}"
            live = await phone.websocket(f"/ws/sessions/{session}")
            watch = await phone.websocket("/ws/files")
            # Even a phone that comes from loopback may only watch a known project.
            outside = {"project": str(tmp_path), "path": "elsewhere.txt"}
            assert (await phone.get("/api/files/open?" + urlencode(outside))).status == 403
            await watch.send_json({"watch": [outside, {"session": session, "path": text.name, "version": "old"}]})
            first = await watch.receive_json()
            assert (first["path"], first["from"]) == (text.name, "old")
            assert list(files._watched) == [str(text.resolve())]
            text.write_text("one\ntwo\n")
            heard = await watch.receive_json()
            assert (heard["type"], heard["from"]) == ("changed", first["version"])
            assert heard["changes"] == [{"line": 2, "count": 0, "lines": ["two"]}]
            save = {"path": text.name, "text": "three\n", "based_on": heard["version"]}
            assert (await phone.request("PUT", "/api/files/save" + where, json=save)).json()["state"] == "saved"
            assert (await watch.receive_json())["by"] == "person" and text.read_text() == "three\n"
            shown = await phone.request("POST", "/api/env/show" + where, json={"path": ".env", "name": "API_KEY"})
            assert shown.json() == {"value": "only-on-the-phone"} and shown.headers["cache-control"] == "no-store"
            await live.send_json({"type": "ping"})
            # The change to the file is news about the work too. On a slow computer it comes before the answer.
            while (answer := await live.receive_json()).get("type") == "work_updated":
                pass
            assert answer == {"type": "pong"}

            book.remove(keys.id)
            for stream in (live, watch):
                with pytest.raises(Left):
                    while True:
                        msg = await asyncio.wait_for(stream.receive_json(), timeout=2.0)
                        assert stream is live and msg.get("type") == "work_updated"
            await _until(lambda: not app.state.live_sockets)
            assert not files._watched and files._watcher._queue is None
            await phone.leave()


async def test_large_bodies_both_ways() -> None:
    async with FakeRelay() as fake, far_mac(echo, fake.url) as mac:
        await _until(lambda: mac.relay.connected)
        phone = await RelayPhone.connect(mac.link())
        body = bytes(range(251)) * 20_000
        assert (await phone.request("PUT", "/", body=body)).body == body


async def test_a_large_answer_waits_for_the_phone_and_not_in_memory() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await _answer(send, bytes(8 * WINDOW)) if scope["path"] == "/big" else await echo(scope, receive, send)

    async with FakeRelay() as fake, far_mac(app, fake.url) as mac:
        await _until(lambda: mac.relay.connected)
        phone = await RelayPhone.connect(mac.link())
        big = await phone.start("GET", "/big")
        await big.head()
        for _ in range(10):
            assert (await phone.request("PUT", "/", body=b"small")).body == b"small"
        # Nobody reads the big one, so only its window was sent.
        sent = sum(len(text) for to, text in fake.seen if to == "phone")
        assert sent < 1.4 * WINDOW
        assert len(b"".join([part async for part in big.body()])) == 8 * WINDOW


async def test_a_relay_that_takes_nothing_any_more_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    # More than what an answer may have waiting there, as in earnest.
    monkeypatch.setattr(relay_module, "MAX_UNREAD", 2 << 20)
    async with FakeRelay() as fake, far_mac(echo, fake.url) as mac:
        await _until(lambda: mac.relay.connected)
        link = mac.link()
        keys = Keys.from_code(link)
        phone = await RelayPhone.connect(link, keys=keys)
        assert len((await phone.request("PUT", "/", body=bytes(3_000_000))).body) == 3_000_000
        # Nothing is left of what was counted, however much it was.
        await _until(lambda: mac.relay._waiting_bytes == 0)
        fake.is_deaf = True
        while mac.relay.connected:
            assert mac.relay._waiting_bytes < 3 << 20
            for _ in range(500):
                phone.put(b"P", 0)
            await asyncio.sleep(0.01)
        assert not mac.is_here()
        fake.is_deaf = False
        await _until(lambda: mac.relay.connected)
        # Nothing of before is counted here. What the phone still had on its way is answered first.
        await _until(lambda: mac.relay._waiting_bytes == 0)
        await (await RelayPhone.connect(link, keys=keys)).get("/")


async def test_a_phone_that_goes_and_comes_back() -> None:
    finished = asyncio.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await _body(receive)
        assert (await receive())["type"] == "http.disconnect"
        finished.set()

    async with FakeRelay() as fake, far_mac(app, fake.url) as mac:
        await _until(lambda: mac.relay.connected)
        link = mac.link()
        phone = await RelayPhone.connect(link)
        await phone.start("POST", "/", body=b"x")
        await _until(mac.is_here)
        phone.socket.transport.abort()
        await asyncio.wait_for(finished.wait(), 1)
        assert not mac.is_here()
        assert mac.relay.phones == {}


async def test_the_relay_goes_away_and_comes_back() -> None:
    fake = FakeRelay()
    async with fake:
        port = fake.port
        async with far_mac(echo, fake.url) as mac:
            await _until(lambda: mac.relay.connected)
            link = mac.link()
            phone = await RelayPhone.connect(link)
            await _until(mac.is_here)
            await fake.__aexit__()
            await _until(lambda: not mac.relay.connected)
            await asyncio.wait_for(phone.ended.wait(), 1)
            assert not mac.is_here()
            await asyncio.sleep(0.1)
            back = FakeRelay()
            back.port = port
            async with back:
                await _until(lambda: mac.relay.connected)
                again = await RelayPhone.connect(mac.link())
                assert (await again.request("PUT", "/", body=b"x")).body == b"x"


async def test_the_proof_of_the_code_opens_the_room_and_no_other() -> None:
    async with FakeRelay() as fake, far_mac(echo, fake.url) as mac:
        await _until(lambda: mac.relay.connected)
        assert fake.proofs is not None and fake.proofs[0] != fake.proofs[1]
        assert mac.config.wormhole_host_secret not in fake.proofs
        link = mac.link()
        with pytest.raises(websockets.InvalidStatus):
            await RelayPhone.connect(link.replace("proof=", "proof=x"))
        await (await RelayPhone.connect(link)).leave()


# ---------------------------------------------------------------------------
# A relay that lies
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lie", ["twice", "to another", "reflected", "dropped", "swapped", "changed"])
@pytest.mark.parametrize("way", ["host", "phone"])
async def test_a_lie_ends_the_line_and_changes_nothing(lie: str, way: str) -> None:
    seen: list[bytes | None] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        seen.append(await _body(receive))
        await _answer(send, seen[-1] or b"")

    async with FakeRelay() as fake, far_mac(app, fake.url) as mac:
        await _until(lambda: mac.relay.connected)
        phone, other = await RelayPhone.connect(mac.link()), await RelayPhone.connect(mac.link())
        assert (await phone.request("PUT", "/", body=b"one")).body == b"one"
        assert (await other.request("PUT", "/", body=b"two")).body == b"two"
        count, held = [0], []
        names = list(fake.phones)

        def lying(to: str, name: str, text: str) -> list[tuple[str, str]]:
            if to != way or name != names[0]:
                return [(name, text)]
            count[0] += 1
            if count[0] != 2 and not held:
                return [(name, text)]
            if lie == "twice":
                return [(name, text)] * 2
            if lie == "to another":
                return [(names[1], text)]
            if lie == "reflected":
                asyncio.get_running_loop().create_task(
                    fake.phones[name].send(text) if to == "host" else fake.to_host(name, text)
                )
                return []
            if lie == "dropped":
                return []
            if lie == "swapped":
                held.append(text)
                return [(name, one) for one in reversed(held)] if len(held) == 2 else []
            return [(name, base64.b64encode(bytes([base64.b64decode(text)[0] ^ 1]) + base64.b64decode(text)[1:]).decode())]

        fake.lie = lying
        with pytest.raises((Left, TimeoutError)) as end:
            for _ in range(5):
                assert (await asyncio.wait_for(phone.request("PUT", "/", body=b"three"), 0.3)).body == b"three"
        if end.type is TimeoutError:
            # Something is missing and nothing came after it yet. Whatever comes next shows it.
            phone.put(b"P", 0)
            phone.put(b"P", 0)
        await asyncio.wait_for(phone.ended.wait(), 1)
        assert phone.pongs == 0
        assert set(seen) <= {b"one", b"two", b"three", None}


async def test_words_of_the_relay_that_make_no_sense() -> None:
    async with FakeRelay() as fake, far_mac(echo, fake.url) as mac:
        await _until(lambda: mac.relay.connected)
        phone = await RelayPhone.connect(mac.link())
        assert fake.host is not None
        for text in [
            "", "no json", "[]", "1", "null", "[" * 50_000, '{"type":"wormhole_frame"}',
            '{"type":"wormhole_frame","peer_id":"","envelope":"AA=="}',
            '{"type":"wormhole_frame","peer_id":7,"envelope":"AA=="}',
            json.dumps({"type": "wormhole_frame", "peer_id": "x" * 65, "envelope": "AA=="}),
            '{"type":"wormhole_frame","peer_id":"a","envelope":7}',
            '{"type":"wormhole_frame","peer_id":"a","envelope":"no base64"}',
            '{"type":"wormhole_peer","peer_id":"a","online":false}',
        ]:
            await fake.host.send(text)
        assert (await phone.request("PUT", "/", body=b"still here")).body == b"still here"
        # Any number of phones that are none.
        for number in range(500):
            await fake.to_host(f"none-{number}", base64.b64encode(bytes(115)).decode())
            await fake.to_host(f"half-{number}", "")
        assert (await phone.request("PUT", "/", body=b"still here")).body == b"still here"
        assert len(mac.relay.phones) <= relay_module.MAX_PEERS


async def test_strangers_in_the_room_do_not_push_out_a_phone() -> None:
    async with FakeRelay() as fake, far_mac(echo, fake.url) as mac:
        await _until(lambda: mac.relay.connected)
        phone = await RelayPhone.connect(mac.link())
        await _until(mac.is_here)
        name = next(iter(fake.phones))
        greeting = base64.b64encode(phone_hello(mac)).decode()
        for number in range(3 * relay_module.MAX_PEERS):
            await fake.to_host(f"half-{number}", greeting)
        assert (await phone.request("PUT", "/", body=b"x")).body == b"x"
        assert name in mac.relay.phones


def phone_hello(mac: FarMac) -> bytes:
    from tests.phone import Keys

    return Keys.from_code(mac.link()).greet().hello


# ---------------------------------------------------------------------------
# When it says no
# ---------------------------------------------------------------------------


async def test_it_never_follows_to_another_place() -> None:
    """The proofs of the room would go to whoever is there."""
    elsewhere: list[Any] = []
    asked = 0

    async def trap(socket: Any) -> None:
        elsewhere.append(socket)

    def send_away(*_: Any) -> Response:
        nonlocal asked
        asked += 1
        return Response(302, "Found", Headers({"Location": f"ws://127.0.0.1:{port}/"}))

    async with websockets.serve(trap, "127.0.0.1", 0) as other:
        port = next(iter(other.sockets)).getsockname()[1]
        async with websockets.serve(trap, "127.0.0.1", 0, process_request=send_away) as moved:
            url = f"http://127.0.0.1:{next(iter(moved.sockets)).getsockname()[1]}"
            async with far_mac(echo, url) as mac:
                await _until(lambda: asked >= 2)
                assert elsewhere == [] and not mac.relay.connected


@pytest.mark.parametrize("why", ["room_auth_mismatch", "host_superseded"])
async def test_it_does_not_ask_again_when_that_cannot_help(why: str) -> None:
    asked = 0

    async def replaced(socket: Any) -> None:
        await socket.close(4009, "Host superseded")

    def check(*_: Any) -> Response | None:
        nonlocal asked
        asked += 1
        return Response(403, "Forbidden", Headers()) if why == "room_auth_mismatch" else None

    async with websockets.serve(replaced, "127.0.0.1", 0, process_request=check) as server:
        url = f"http://127.0.0.1:{next(iter(server.sockets)).getsockname()[1]}"
        async with far_mac(echo, url) as mac:
            await _until(lambda: mac.relay.parked_reason)
            await asyncio.sleep(0.15)
            assert (mac.relay.parked_reason, asked) == (why, 1)


async def test_a_relay_that_ends_every_call_is_asked_less_and_less() -> None:
    calls: list[float] = []

    async def hang_up(socket: Any) -> None:
        calls.append(time.monotonic())
        await socket.close(1012)

    async with websockets.serve(hang_up, "127.0.0.1", 0) as server:
        url = f"http://127.0.0.1:{next(iter(server.sockets)).getsockname()[1]}"
        async with far_mac(echo, url):
            await _until(lambda: len(calls) == 5)
    pauses = [b - a for a, b in zip(calls, calls[1:], strict=False)]
    assert pauses[-1] > 3 * pauses[0]
