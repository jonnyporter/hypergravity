"""Only isolated settings, TestClient scopes and an in-memory relay."""

import asyncio
import base64
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from hypergravity_server.channel import Listener
from hypergravity_server.config import load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.main import create_app, dispatch_ws_client_event
from hypergravity_server.noise import Channel, Initiator, identity
from hypergravity_server.phone_relay import PhoneRelay

MAC = "http://127.0.0.1:43100"
LAN = "http://192.0.2.10:43100"
REMOTE = ("192.0.2.5", 49100)
LOCAL = ("127.0.0.1", 49100)


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "helper.json"))
    cfg = load_or_create_config()
    cfg.port = 43100
    cfg.default_workspace = str(tmp_path)
    app = create_app(config=cfg, db=Database(tmp_path / "db"), enable_mdns=False, enable_wormhole=False)

    @app.post("/api/upload")
    async def upload(request: Request) -> dict[str, int]:
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
        return {"bytes": total}

    @app.get("/api/stream")
    async def stream() -> StreamingResponse:
        async def parts():
            yield b"first"
            await asyncio.sleep(0)
            yield b"more"
        return StreamingResponse(parts())

    return app


def start(ws: Any, key: bytes) -> Channel:
    phone = Initiator(key)
    ws.send_bytes(phone.hello)
    return phone.finish(ws.receive_bytes())


def request(ws: Any, channel: Channel, index: int, path: str, body: bytes = b"") -> tuple[int, bytes]:
    number = index.to_bytes(4)
    header = {"method": "POST" if body else "GET", "path": path, "body": bool(body)}
    ws.send_bytes(channel.seal(b"H" + number + json.dumps(header).encode()))
    if body:
        for pos in range(0, len(body), 50000):
            ws.send_bytes(channel.seal(b"D" + number + body[pos:pos + 50000]))
        ws.send_bytes(channel.seal(b"E" + number))
    head = channel.open(ws.receive_bytes())
    assert head[:5] == b"R" + number
    answer = bytearray()
    while True:
        part = channel.open(ws.receive_bytes())
        assert part[1:5] == number and part[:1] in (b"D", b"E")
        answer.extend(part[5:])
        if part[:1] == b"E":
            return json.loads(head[5:])["status"], bytes(answer)


def test_outer_boundary_and_phone(app: Any) -> None:
    network = Listener(app)
    with TestClient(network, base_url=MAC, client=LOCAL) as mac:
        cfg = app.state.config
        headers = {"Authorization": f"Bearer {cfg.token}"}
        remote = TestClient(network, base_url=LAN, client=REMOTE)
        for host, address in [(REMOTE, LAN), (REMOTE, MAC), (LOCAL, LAN), (("::1", 1000), MAC)]:
            public = TestClient(network, base_url=address, client=host)
            for path in ["/health", "/api/status", "/api/pairing", "/openapi.json"]:
                reply = public.get(path, headers={**headers, "X-Forwarded-For": "127.0.0.1"})
                assert reply.status_code == 426
                assert reply.json() == {"detail": "Update the phone app."}
        with pytest.raises(WebSocketDisconnect):
            with remote.websocket_connect("/ws/sessions/a", headers=headers):
                pytest.fail("Plain WebSocket accepted")
        session = mac.post("/api/sessions", headers=headers, json={}).json()["id"]
        with pytest.raises(WebSocketDisconnect):
            with mac.websocket_connect(f"ws://127.0.0.1:43100/ws/sessions/{session}?token={cfg.token}"):
                pytest.fail("Query credential accepted")

        reply = mac.post("/api/pairing", headers=headers)
        assert reply.status_code == 200 and cfg.token not in reply.text
        qr = parse_qs(urlsplit(reply.json()["pairing_uri"]).query)
        invitation = base64.urlsafe_b64decode(qr["invite"][0] + "=")
        with remote.websocket_connect("/v3") as ws:
            tunnel = start(ws, invitation)
            ws.send_bytes(tunnel.seal(b"PPhone"))
            result = tunnel.open(ws.receive_bytes())
            assert result[:1] == b"P" and len(result) == 33
            key = result[1:]
        with remote.websocket_connect("/v3") as ws:
            tunnel = start(ws, key)
            ws.send_bytes(tunnel.seal(b"C"))
            assert tunnel.open(ws.receive_bytes()) == b"C"
            assert request(ws, tunnel, 1, "/api/stream") == (200, b"firstmore")
            assert request(ws, tunnel, 2, "/api/upload", bytes(600000)) == (200, b'{"bytes":600000}')
            for index, path in enumerate(("/api/pairing", "/api/settings", "/api/devices"), 3):
                assert request(ws, tunnel, index, path)[0] == 403
            number = (6).to_bytes(4)
            ws.send_bytes(tunnel.seal(b"W" + number + session.encode()))
            assert tunnel.open(ws.receive_bytes()) == b"A" + number
            ws.send_bytes(tunnel.seal(b"M" + number + b'{"type":'))
            ws.send_bytes(tunnel.seal(b"F" + number + b'"ping"}'))
            event = tunnel.open(ws.receive_bytes())
            assert event[:5] == b"F" + number and json.loads(event[5:])["type"] == "pong"
            listing = mac.get("/api/devices", headers=headers).json()["devices"]
            assert listing[0]["connected"] and listing[0]["name"] == "Phone"
            assert mac.delete("/api/devices/" + listing[0]["id"], headers=headers).status_code == 200
            with pytest.raises(WebSocketDisconnect):
                ws.receive_bytes()
        for invalid in (invitation, key):
            with remote.websocket_connect("/v3") as ws:
                ws.send_bytes(Initiator(invalid).hello)
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_bytes()


async def test_same_exchange_through_relay(app: Any) -> None:
    async with app.router.lifespan_context(app):
        relay = PhoneRelay(app=app, config=app.state.config, dispatch_client_event=dispatch_ws_client_event)
        outgoing: asyncio.Queue[bytes] = asyncio.Queue()

        class Wire:
            async def send(self, text: str) -> None:
                frame = json.loads(text)
                assert frame["peer_id"] == "a"
                outgoing.put_nowait(base64.b64decode(frame["envelope"]))

        wire = Wire()
        relay._ws = wire

        async def deliver(packet: bytes) -> None:
            frame = {"type": "wormhole_frame", "peer_id": "a",
                     "envelope": base64.b64encode(packet).decode()}
            await relay._handle_relay_message(relay._conn_gen, wire, json.dumps(frame))

        book = app.state.devices
        invite = base64.urlsafe_b64decode(book.invite() + "=")
        key = book.enroll(identity(invite).hex(), "Relay phone")
        async with asyncio.timeout(5):
            await deliver(b'{"v":2,"type":"wormhole_hello"}')
            assert not relay._phones
            phone = Initiator(key)
            await deliver(phone.hello)
            channel = phone.finish(await outgoing.get())
            await deliver(channel.seal(b"C"))
            assert channel.open(await outgoing.get()) == b"C"
            await deliver(channel.seal(b'H0001{"method":"GET","path":"/health"}'))
            assert channel.open(await outgoing.get()).startswith(b"R0001")
            reply = channel.open(await outgoing.get())
            assert reply[:5] == b"E0001"
            assert json.loads(reply[5:])["server_id"] == app.state.config.server_id
            assert book.revoke(identity(key).hex())
            assert await outgoing.get() == b""
            assert not book.summary()
        await relay._cleanup_all_peers_async()
