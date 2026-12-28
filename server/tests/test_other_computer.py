"""The public HG3 examples and a Windows-shaped responder on the real channel."""

import asyncio
import base64
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from hypergravity_server import model_wire, noise
from hypergravity_server.config import derive_key, encode_key
from hypergravity_server.devices import VERSION, secret_id
from tests.fake_relay import FakeRelay
from tests.test_channel import _answer, _until, serving
from tests.test_relay import far_mac

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "docs/plan/computers/vectors.json"


def vectors() -> str:
    def fixed(n: int) -> bytes:
        return bytes(range(n * 32, n * 32 + 32))

    client, host, left, right = (X25519PrivateKey.from_private_bytes(fixed(n)) for n in range(4))
    invite = fixed(4)
    caller = noise.Initiator(client, noise.public(host), VERSION, secret_id(invite), ephemeral=left)
    listener = noise.Responder(host, VERSION, caller.message)
    answer, h = listener.answer(invite, noise.public(host), ephemeral=right)
    identity, c = caller.finish(invite, answer)
    if identity != noise.public(host) or listener.phone != noise.public(client) or listener.payload != secret_id(invite):
        raise ValueError("Wrong handshake")
    room = encode_key(fixed(5)[:18])
    frames = []
    for source, target, frame in [
        (c, h, b'N' + bytes(4) + b'{"name":"Studio","model":"Mac","app":"1"}'),
        (c, h, b'P' + bytes(4)), (h, c, b'Q' + bytes(4)),
        (c, h, b'H' + (1).to_bytes(4) + b'{"method":"GET","path":"/health","headers":{},"body":false}'),
        (h, c, b'H' + (1).to_bytes(4) + b'{"status":200,"headers":{}}'),
        (h, c, b'E' + (1).to_bytes(4) + b'{"server_id":"box","hostname":"Tower","version":"1","os":"windows","model_stream":1}'),
        (c, h, b'W' + (2).to_bytes(4) + model_wire.PATH.encode()),
        (h, c, b'W' + (2).to_bytes(4)),
        (c, h, b'T' + (2).to_bytes(4) + b'{"version":1,"model_id":"m","messages":[{"role":"user","content":"Hi"}]}'),
        (h, c, b'T' + (2).to_bytes(4) + b'{"kind":"content_delta","text":"Hello"}'),
        (h, c, b'T' + (2).to_bytes(4) + b'{"kind":"done","finish_reason":"stop"}'),
        (c, h, b'X' + (2).to_bytes(4) + (1000).to_bytes(2)),
    ]:
        packet = source.seal(frame)
        if target.open(packet) != frame:
            raise ValueError("Wrong frame")
        frames.append({"from": "client" if source is c else "host", "plain_hex": frame.hex(),
                       "tcp_hex": (len(packet).to_bytes(2) + packet).hex(),
                       "relay": base64.b64encode(packet).decode()})
    boundary = {}
    for count in range(sum(f["from"] == "client" for f in frames), 1026):
        packet = c.seal(b"P" + bytes(4))
        h.open(packet)
        if count >= 1023:
            boundary[count] = packet.hex()
    return json.dumps({
        "fixed_hex": {k: fixed(n).hex() for n, k in enumerate(
            ("client_private", "host_private", "client_ephemeral", "host_ephemeral", "invite", "room_seed", "host_secret", "proof")
        )},
        "mac": encode_key(noise.public(host)), "invite": encode_key(invite),
        "place": room, "proof": encode_key(fixed(7)),
        "host_auth": encode_key(derive_key(fixed(6), "hypergravity-wormhole-host-v1:" + room)),
        "selector": encode_key(secret_id(invite)), "hello_hex": (VERSION + caller.message).hex(),
        "answer_hex": answer.hex(), "frames": frames, "more_pings_hex": boundary,
    }, indent=2) + "\n"


def test_public_examples() -> None:
    if VECTORS.read_text(encoding="utf-8") != vectors():
        pytest.fail("The published HG3 examples changed")


async def probe(path: Path, fields: dict[str, str], expected: str, code: int) -> None:
    path.write_text("hypergravity://pair?" + urlencode(fields), encoding="utf-8")
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(ROOT / "server/tools/other_computer.py"), str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await process.communicate()
    for value in ("hypergravity://", "never-echo", fields["invite"], fields["mac"], fields.get("proof", "never-echo")):
        if value.encode() in out:
            pytest.fail("Checker printed private data")
    assert process.returncode == code and expected.encode() in out


@pytest.mark.parametrize("relay", [True, False])
async def test_probe(tmp_path: Path, relay: bool) -> None:
    loaded: bool | str = True

    async def app(scope: Any, receive: Any, send: Any) -> None:
        routes = {
            "/health": {"server_id": "box", "hostname": "Tower", "version": "1", "os": "windows", "model_stream": 1},
            "/api/devices/me": {"rights": scope["rights"]},
            "/api/models": {"models": [{"id": "m", "display_name": "Model", "loaded": loaded}]},
        }
        if scope["type"] == "http":
            await _answer(send, json.dumps(routes[scope["path"]]).encode())
            return
        await receive()
        await send({"type": "websocket.accept"})
        request = json.loads((await receive())["text"])
        if request["model_id"] == "m" and scope["path"] == "/ws/models/answer":
            for event in ({"kind": "content_delta", "text": "never-echo"}, {"kind": "done", "finish_reason": "stop"}):
                await send({"type": "websocket.send", "text": json.dumps(event)})
        await send({"type": "websocket.close"})

    async with FakeRelay() as fake, (far_mac(app, fake.url) if relay else serving(app)) as peer:
        fields = {"server_id": "box", "mac": peer.book.public_key}
        if relay:
            await _until(lambda: peer.relay.connected)
            fields.update(relay=fake.url, proof=peer.config.wormhole_client_proof, place=peer.config.wormhole_room_id)
        else:
            fields.update(lan=f"http://127.0.0.1:{peer.port}")
        for rights, expected, code in (("all", "answer passed", 0), ("look", "rights", 1)):
            fields["invite"] = peer.book.invite(kind="mac", rights=rights)
            await probe(tmp_path / "link", fields, expected, code)
        loaded = "never-echo"
        fields["invite"] = peer.book.invite(kind="mac", rights="all")
        await probe(tmp_path / "link", fields, "models[0].loaded", 1)


if __name__ == "__main__":
    VECTORS.write_text(vectors(), encoding="utf-8")
