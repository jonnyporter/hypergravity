"""A phone from before version 3 and a Mac from today. It hears what to do, and nothing is lost."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import websockets
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from hypergravity_server import relay as relay_module
from hypergravity_server.before import HEADER, WORDS, Before
from hypergravity_server.config import (
    decode_key,
    derive_key,
    encode_key,
    get_config_path,
    load_or_create_config,
    name_of_old_token,
)
from hypergravity_server.db import Database
from hypergravity_server.main import create_app
from tests.fake_relay import FakeRelay
from tests.phone import DoorPhone, Keys, RelayPhone
from tests.test_channel import _ask, _pair, _until, helper

TOKEN, ROOM, KEY = "t" * 43, "r" * 24, encode_key(bytes(range(32)))
BEARER = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def settings(tmp_path: Path) -> dict[str, Any]:
    """The settings file that the last version from before has left."""
    old = {
        "token": TOKEN, "port": 9123, "server_id": "the-same", "default_model": "mine", "default_workspace": str(tmp_path),
        "wormhole_room_id": ROOM, "wormhole_key_b64": KEY, "wormhole_host_secret": encode_key(bytes(32)),
    }
    get_config_path().parent.mkdir(parents=True, exist_ok=True)
    get_config_path().write_text(json.dumps(old))
    return old


async def _phones(mac: httpx.AsyncClient) -> tuple[bool, bool]:
    told = (await mac.get("/api/devices")).json()
    return told["paired_before"], told["old_phone_here"]


async def test_an_old_app_at_home(tmp_path: Path) -> None:
    async with (
        helper(tmp_path) as (_, mac, port),
        httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as old,
    ):
        # It asks first whether this is its Mac, and shows nothing of what else comes otherwise.
        health = await old.get("/health")
        assert health.status_code == 200
        assert (health.json()["app"], health.json()["server_id"]) == ("Hypergravity", "the-same")
        assert await _phones(mac) == (True, False)
        for method, path in [("GET", "/api/status"), ("GET", "/api/models"), ("POST", "/api/sessions"), ("DELETE", "/")]:
            answer = await old.request(method, path, headers=BEARER)
            assert (answer.status_code, answer.json()) == (426, {"detail": WORDS})
            assert "your computer" in WORDS and "Mac" not in WORDS
            assert len(WORDS.encode()) <= 123
            assert answer.headers["upgrade"] == "HG3"
        assert (await old.post("/api/sessions", content=bytes(5_000_000), headers=BEARER)).status_code == 426
        upgrade = b"GET /ws/sessions/1 HTTP/1.1\r\nHost: a\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n"
        assert (await _ask(port, upgrade)).startswith(b"HTTP/1.1 426 ")
        # The app on this Mac may show the code now.
        assert await _phones(mac) == (True, True)
        phone = await DoorPhone.connect(await _pair(mac), port)
        assert (await phone.get("/health")).status == 200
        assert await _phones(mac) == (False, False)
        assert "before" not in {k for k, v in json.loads(get_config_path().read_text()).items() if v}
        # Another old one still hears what to do. The Mac offers no code by itself any more.
        assert (await old.get("/health")).status_code == 200
        assert (await old.get("/api/status", headers=BEARER)).json() == {"detail": WORDS}
        assert await _phones(mac) == (False, False)
        await phone.leave()


async def test_an_old_app_that_scans_the_new_code(tmp_path: Path) -> None:
    async with helper(tmp_path) as (_, mac, port), httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as old:
        told = parse_qs(urlsplit((await mac.post("/api/pairing")).json()["pairing_uri"]).query)
        # It takes no code without a token, and none with half of what it knows of the relay.
        assert not {"wormhole", "room", "ekey"} & set(told)
        assert told["server_id"] == ["the-same"] and told["lan"][0].endswith(":9123")
        answer = await old.get("/api/status", headers={"Authorization": f"Bearer {told['token'][0]}"})
        assert (answer.status_code, answer.json()) == (426, {"detail": WORDS})
        # Whoever only tries keys makes no window open.
        assert await _phones(mac) == (True, False)


@pytest.mark.parametrize(("shown", "address", "is_here"), [
    (BEARER, "192.168.1.20", True),
    ({HEADER: name_of_old_token(TOKEN)}, "192.168.1.20", True),
    (BEARER, "100.101.1.2", False),  # Away, so nobody is at the Mac who could need the code.
    ({"Authorization": "Bearer " + "x" * 43}, "192.168.1.20", False),
    ({HEADER: TOKEN}, "192.168.1.20", False),
    ({"Authorization": "Bearer \xff\xfe"}, "192.168.1.20", False),
    ({}, "192.168.1.20", False),
])
def test_who_makes_the_mac_show_its_code(shown: dict[str, str], address: str, is_here: bool) -> None:
    before = Before(load_or_create_config())
    head = "GET /health HTTP/1.1\r\n" + "".join(f"{name}: {value}\r\n" for name, value in shown.items()) + "\r\n"
    assert before.at_the_door(head.encode("latin-1"), address)[0] == 200
    assert before.is_here is is_here


async def test_requests_that_are_none(tmp_path: Path) -> None:
    async with helper(tmp_path) as (_, _, port):
        for data, start in [
            (b" HTTP/1.1\r\n\r\n", b"HTTP/1.1 426 "), (b"GET HTTP/1.1\r\n\r\n", b"HTTP/1.1 426 "),
            (b"GET / FTP\r\n\r\n", b""), (b"hello\r\n\r\n", b""), (b"GET / HTTP/1.1\r\n" + b"a" * 600_000, b""),
        ]:
            answer = await _ask(port, data)
            assert answer.startswith(start) if start else answer in (b"", b"reset"), data[:20]


async def test_what_was_there_stays(tmp_path: Path) -> None:
    database = Database(tmp_path / "db")
    await database.init()
    kept = await database.create_session(title="From before", workspace_path=str(tmp_path), model_id="mine")
    async with helper(tmp_path) as (app, mac, port):
        config = app.state.config
        assert (config.port, config.server_id, config.default_model) == (9123, "the-same", "mine")
        phone = await DoorPhone.connect(await _pair(mac), port)
        assert [row["id"] for row in (await phone.get("/api/sessions")).json()["sessions"]] == [kept.id]
        assert (await phone.get("/health")).json()["server_id"] == "the-same"
        await phone.leave()


# ---------------------------------------------------------------------------
# Away from home, in the old room at the relay
# ---------------------------------------------------------------------------


class Rooms(FakeRelay):
    """As many as there are names, like the real one."""

    def __init__(self) -> None:
        super().__init__()
        self.rooms: dict[str, FakeRelay] = {}

    def room(self, name: str) -> FakeRelay:
        return self.rooms.setdefault(f"/v1/wormhole/{name}", FakeRelay())

    def _check(self, socket: Any, request: Any) -> Any:
        return self.room(request.path.rsplit("/", 1)[-1])._check(socket, request)

    async def _visit(self, socket: Any) -> None:
        await self.room(socket.request.path.rsplit("/", 1)[-1])._visit(socket)


class OldPhone:
    """The app from then: one key for all, and one encryption for the relay alone."""

    def __init__(self, socket: Any) -> None:
        self.socket, self.count = socket, 0

    @classmethod
    async def connect(cls, url: str) -> OldPhone:
        proof = encode_key(derive_key(decode_key(KEY), f"hypergravity-wormhole-auth-v1:{ROOM}"))
        socket = await websockets.connect(
            f"{url.replace('http', 'ws', 1)}/v1/wormhole/{ROOM}",
            additional_headers={"X-Wormhole-Role": "client", "X-Wormhole-Auth": proof},
        )
        assert json.loads(await socket.recv())["online"] is True
        phone, mine = cls(socket), encode_key(secrets.token_bytes(16))
        await socket.send(json.dumps({"v": 2, "type": "wormhole_hello", "cn": mine}))
        told = json.loads(await socket.recv())
        phone.names = f"{mine}:{told['hn']}"  # type: ignore[attr-defined]
        shown = hmac.new(
            derive_key(decode_key(KEY), f"hypergravity-wormhole-hs-v2:{ROOM}"),
            f"v2:{ROOM}:{phone.names}".encode(), hashlib.sha256,  # type: ignore[attr-defined]
        ).digest()
        assert (told["v"], told["type"], told["cn"], told["sig"]) == (2, "wormhole_welcome", mine, encode_key(shown))
        salt = decode_key(mine) + decode_key(told["hn"])
        phone.to_mac, phone.from_mac = (  # type: ignore[attr-defined]
            AESGCM(derive_key(decode_key(KEY), f"hypergravity-wormhole-{way}-v2:{ROOM}", salt)) for way in ("i2m", "m2i")
        )
        return phone

    async def tell(self, value: dict[str, Any]) -> None:
        self.count += 1
        nonce, about = secrets.token_bytes(12), f"{ROOM}:i2m:{self.names}:{self.count}".encode()  # type: ignore[attr-defined]
        sealed = self.to_mac.encrypt(nonce, json.dumps(value).encode(), about)  # type: ignore[attr-defined]
        await self.socket.send(json.dumps({"v": 2, "s": self.count, "n": encode_key(nonce), "c": encode_key(sealed)}))

    async def ask(self, value: dict[str, Any]) -> dict[str, Any]:
        await self.tell(value)
        told = json.loads(await self.socket.recv())
        about = f"{ROOM}:m2i:{self.names}:{told['s']}".encode()  # type: ignore[attr-defined]
        opened = self.from_mac.decrypt(decode_key(told["n"]), decode_key(told["c"]), about)  # type: ignore[attr-defined]
        return dict(json.loads(opened))

    async def get(self, path: str) -> tuple[int, Any]:
        answer = await self.ask({"kind": "http_req", "req_id": path, "method": "GET", "path": path, "headers": BEARER})
        assert (answer["kind"], answer["req_id"]) == ("http_resp", path)
        return answer["status"], json.loads(base64.b64decode(answer["body_b64"]))


async def test_an_old_app_away_from_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(relay_module, "FIRST_PAUSE", 0.02)
    monkeypatch.setattr(relay_module, "PING_SECONDS", 0.1)
    async with Rooms() as relay:
        monkeypatch.setenv("HYPERGRAVITY_WORMHOLE_URL", relay.url)
        config = load_or_create_config()
        app = create_app(config=config, db=Database(tmp_path / "db"), enable_mdns=False)
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=transport, base_url="http://mac", headers={"Authorization": f"Bearer {config.token}"}
            ) as mac,
        ):
            await _until(lambda: relay.room(ROOM).host is not None and app.state.relay.connected)
            old = await OldPhone.connect(relay.url)
            status, told = await old.get("/health")
            assert (status, told["app"], told["server_id"]) == (200, "Hypergravity", "the-same")
            assert await old.get("/api/status?a=b") == (426, {"detail": WORDS})
            closed = await old.ask({"kind": "ws_open", "channel_id": "c", "session_id": "s", "auth": BEARER["Authorization"]})
            assert closed == {"kind": "ws_closed", "channel_id": "c", "code": 4403, "reason": WORDS}
            # Its person is not at the Mac, so no window opens there.
            assert await _phones(mac) == (True, False)

            # What makes no sense ends its greeting and disturbs nobody else.
            broken = await OldPhone.connect(relay.url)
            for text in ("", "[]", "7", '{"type":"wormhole_hello"}', '{"type":"wormhole_hello","cn":"AA"}', '{"s":1}'):
                await broken.socket.send(text)
            assert (await old.get("/health"))[0] == 200

            # The new room beside it. The first phone in it ends the old one.
            link = (await mac.post("/api/pairing")).json()["pairing_uri"]
            assert Keys.from_code(link)
            phone = await RelayPhone.connect(link)
            await _until(lambda: relay.room(ROOM).host is None)
            assert (await phone.get("/health")).json()["server_id"] == "the-same"
            assert await _phones(mac) == (False, False)
            await phone.leave()


@pytest.mark.parametrize("damage", [{"key": "x"}, {"room": 7}, {"host_secret": None}, {"token": 7}, "nothing"])
def test_what_is_kept_can_be_damaged(damage: Any) -> None:
    load_or_create_config()
    path = get_config_path()
    saved = json.loads(path.read_text())
    saved["before"] = {**saved["before"], **damage} if isinstance(damage, dict) else damage
    path.write_text(json.dumps(saved))
    kept = load_or_create_config().before
    assert kept in (None, {"token": name_of_old_token(TOKEN)})
