"""Opt-in only. A generated change through both codecs and a paired loopback phone."""

import asyncio
import base64
import json
import sys
from contextlib import AsyncExitStack
from pathlib import Path

import pytest

from hypergravity_server import screen_stream
from hypergravity_server.computer.hands import Hands
from hypergravity_server.relay import Relay
from tests.fake_relay import FakeRelay
from tests.test_rights import _pair_with, _running_helper
from tests.test_screen import MadeUpHands, enabled, picture, pin, sign


async def test_picture_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = Path(__file__).resolve().parents[2]
    files = ["hands/Sources/HandsKit/ScreenEncoder.swift", "shared/Networking/ScreenDecoder.swift", "bench/ScreenFrames.swift"]
    source = tmp_path / "frames.swift"
    source.write_text("\n".join((root / name).read_text() for name in files))
    frames = await asyncio.create_subprocess_exec("swift", source, stdin=asyncio.subprocess.PIPE,
                                                  stdout=asyncio.subprocess.PIPE, limit=8 * 1024**2)

    async def line(text: bytes) -> bytes:
        assert frames.stdin and frames.stdout
        frames.stdin.write(text + b"\n")
        await frames.stdin.drain()
        reply = await asyncio.wait_for(frames.stdout.readline(), 20)
        assert reply
        return reply.strip()

    monkeypatch.setattr(screen_stream, "Hands", MadeUpHands)
    try:
        async with _running_helper(tmp_path) as (app, mac, port):
            _, phone, key = await enabled(app, mac, port)
            try:
                for codec in ("hevc", "h264"):
                    assert await line(codec.encode()) == b"ready"
                    stream = await phone.websocket("/ws/screen")
                    await stream.send_json(sign(key, await stream.receive_json(), codec=codec))
                    while not (viewer := app.state.screen.active):
                        await asyncio.sleep(0.001)
                    samples = []
                    for n in range(1, 41):
                        change = base64.b64decode(await line(b"change"))
                        viewer.hands.changes.put_nowait(change)
                        data = await picture(stream)
                        assert data == change
                        assert data[0] == (2 if codec == "hevc" else 1)
                        samples.append(float(await line(base64.b64encode(data))))
                        await stream.send_json({"ack": n})
                    await stream.send_json({"stop": True})
                    assert await stream.receive_json() == {"end": "stopped"}
                    print(f"codec byte {data[0]}, 1280x720, 40 changes in ms, first {samples[0]:.2f}, "
                          f"median {sorted(samples)[19]:.2f}, p95 {sorted(samples)[37]:.2f}, max {max(samples):.2f}")
                    assert sorted(samples)[37] < 150
            finally:
                await phone.leave()
    finally:
        if frames.stdin:
            frames.stdin.close()
        try:
            await asyncio.wait_for(frames.wait(), 2)
        except TimeoutError:
            frames.kill()
            await frames.wait()


@pytest.mark.parametrize("route", ["home", "relay"])
async def test_swift_phone(route: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CPU only. The Swift channel with generated pairing and signing keys."""
    root = Path(__file__).resolve().parents[2]
    shared = root / "shared" / "Networking"
    files = [shared / name for name in ("Noise.swift", "PhoneKeys.swift", "MacLine.swift", "MacChannel.swift")]
    source = tmp_path / "phone.swift"
    source.write_text("\n".join(path.read_text() for path in [*files, root / "bench" / "ScreenPhone.swift"]))

    def fake(*, arguments: list[str]) -> Hands:
        return Hands(program=Path(sys.executable), arguments=[str(Path(__file__).with_name("fake_screen.py")), *arguments])

    monkeypatch.setattr(screen_stream, "Hands", fake)
    async with _running_helper(tmp_path) as (app, mac, port), AsyncExitStack() as stack:
        keys, setup = await _pair_with(mac, port)
        try:
            signer = await pin(app, mac, setup, keys.id, "see")
        finally:
            await setup.leave()
        pairing = base64.urlsafe_b64encode(keys.mac + keys.secret + keys.own.private_bytes_raw()).decode().rstrip("=")
        body = {"pairing": "v3." + pairing, "port": str(port),
                "signer": base64.b64encode(signer.private_numbers().private_value.to_bytes(32, "big")).decode()}
        if route == "relay":
            remote = await stack.enter_async_context(FakeRelay())
            config = app.state.config
            relay = Relay(app, app.state.devices, config, remote.url)
            relay.start()
            stack.push_async_callback(relay.stop)
            async with asyncio.timeout(5):
                while not relay.connected:
                    await asyncio.sleep(0.01)
            body.update(port=str(remote.port), room=config.wormhole_room_id, proof=config.wormhole_client_proof)

        proc = await asyncio.create_subprocess_exec("swift", "-disable-sandbox", source, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE)
        try:
            data, _ = await asyncio.wait_for(proc.communicate(json.dumps(body).encode() + b"\n"), 40)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        assert proc.returncode == 0
        samples = json.loads(data)
        assert len(samples) == 40
        print(f"1280x720, zlib to Swift over {route}, 40 changes in ms, first {samples[0]:.2f}, "
              f"median {sorted(samples)[19]:.2f}, p95 {sorted(samples)[37]:.2f}, max {max(samples):.2f}")
        assert sorted(samples)[37] < 150
