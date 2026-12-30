"""Only a current owner's phone may check or see the Mac."""

import asyncio
import base64
import json
import os
import sys
import time
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from httpx import AsyncClient

from hypergravity_server import screen, screen_stream, words
from hypergravity_server.computer.hands import Hands, HandsGone, HandsProblem
from hypergravity_server.pairing import new_pairing_code, pairing_places
from hypergravity_server.relay import Relay
from tests.fake_relay import FakeRelay
from tests.fake_screen import COLOR, HEIGHT, PAPER, WIDTH
from tests.phone import DoorPhone, Keys, Left, RelayPhone, Stream
from support.rights import is_private
from tests.test_rights import _pair_with, _running_helper


async def test_check_is_words_only_over_the_channel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with _running_helper(tmp_path) as (app, mac, port):
        ask = AsyncMock(return_value={"locked": True, "recording": False, "lid_closed": True,
                                     "question": "bad", "picture": "private"})
        monkeypatch.setattr(app.state.computer.hands, "ask", ask)
        path = "/api/screen/check"
        assert (await mac.get(path)).status_code == 403
        for kind, access in (("mac", "all"), ("phone", "answer"), ("phone", "look")):
            _, other = await _pair_with(mac, port, kind=kind, rights=access)
            try:
                assert (await other.get(path)).status == 403
            finally:
                await other.leave()
        ask.assert_not_awaited()
        _, owner = await _pair_with(mac, port)
        try:
            answer = await owner.get(path)
            assert answer.status == 200
            assert answer.json() == {"locked": True, "lid_closed": True, "recording": False, "low_disk": False,
                                     "busy": False, "waiting": [], "mode": "off", "prepared": False}
            ask.assert_awaited_once_with("mac_check", limit=3)
        finally:
            await owner.leave()


async def test_waiting_survives_missing_hands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = Mock(db_path=tmp_path / "db")
    row = SimpleNamespace(id="s", agent_id="codex", has_pending_question=True, has_pending_approval=True)
    db.list_sessions = AsyncMock(return_value=[row])
    db.list_pending_approvals = AsyncMock(return_value=[SimpleNamespace(summary="Save a file?")])
    db.list_pending_questions = AsyncMock(return_value=[SimpleNamespace(question="Use private?")])
    computer = Mock(mac_check=AsyncMock(side_effect=HandsGone("missing")))
    computer.scrub = lambda sid, text: text.replace("private", "***")
    monkeypatch.setattr(screen, "free_bytes", lambda path: 4 * 1024**3)
    assert await screen.check_mac(db, computer, lambda sid: sid == "s") == {
        "busy": True, "low_disk": True,
        "waiting": [{"agent": "Codex", "session": "s", "why": "Save a file?"},
                    {"agent": "Codex", "session": "s", "why": "Use ***?"}],
    }


class MadeUpHands:
    def __init__(self, *, arguments: list[str]) -> None:
        assert arguments == ["--screen"]
        self.generation = 1
        self.is_running = True
        self.changes: asyncio.Queue[bytes] = asyncio.Queue()
        self.calls: list[dict] = []
        self.closed = False

    async def ask(self, what: str, **fields: object) -> dict:
        self.calls.append({"do": what, **fields})
        if what == "start":
            return {"done": True}
        assert fields["of"] == 1
        if what == "input":
            return {"done": True}
        assert what == "next"
        return {"frame": base64.b64encode(await self.changes.get()).decode()}

    async def close(self) -> None:
        self.closed = True


def public(key: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"key": base64.b64encode(raw).decode()}


def sign(key: ec.EllipticCurvePrivateKey, challenge: dict, mode: str = "see", codec: str = "hevc") -> dict[str, str]:
    data = f"screen/1|{challenge['challenge']}|{mode}|{codec}".encode()
    proof = key.sign(data, ec.ECDSA(hashes.SHA256()))
    return {"mode": mode, "codec": codec, "signature": base64.b64encode(proof).decode()}


async def decide(mac: AsyncClient, path: str, mode: str) -> dict[str, str]:
    proposed = {"method": "PATCH", "path": path, "body": {"mode": mode}}
    view = await mac.post("/api/sure", json=proposed)
    assert view.status_code == 200 and view.json()["required"]
    info = view.json()
    assert info["title"] == words.sure_screen(info["facts"][0])
    assert info["facts"][-1] == (words.SURE_CONTROL if mode == "control" else words.SURE_SEE)
    return {"X-Hypergravity-Sure": "1", "X-Hypergravity-Code": view.json()["code"]}


async def enabled(app: FastAPI, mac: AsyncClient, port: int, mode: str = "see") -> tuple[str, DoorPhone, ec.EllipticCurvePrivateKey]:
    keys, phone = await _pair_with(mac, port)
    key = await pin(app, mac, phone, keys.id, mode)
    return keys.id, phone, key


async def pin(app: FastAPI, mac: AsyncClient, phone: DoorPhone | RelayPhone, device: str, mode: str) -> ec.EllipticCurvePrivateKey:
    app.state.callers = Mock(problem=AsyncMock(return_value=None), is_app=Mock(return_value=True))
    path = f"/api/screen/{device}"
    key = ec.generate_private_key(ec.SECP256R1())
    assert (await phone.request("POST", "/api/screen/key", json=public(key))).status == 200
    headers = await decide(mac, path, mode)
    assert (await mac.patch(path, json={"mode": mode}, headers=headers)).status_code == 200
    return key


async def picture(stream: Stream) -> bytes:
    data = bytearray()
    while True:
        kind, part = await asyncio.wait_for(stream.next(), 3)
        assert kind in (b"B", b"F")
        data.extend(part)
        if kind == b"F":
            return bytes(data)


async def test_screen_over_the_relay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hands = MadeUpHands(arguments=["--screen"])
    monkeypatch.setattr(screen_stream, "Hands", lambda **kw: hands)
    async with asyncio.timeout(10), FakeRelay() as fake, _running_helper(tmp_path) as (app, mac, port):
        config, book = app.state.config, app.state.devices
        relay = Relay(app, book, config, fake.url)
        relay.start()
        try:
            while not relay.connected:
                await asyncio.sleep(0.01)
            places = pairing_places(config, lan_url=f"http://127.0.0.1:{port}", tailscale_url=None, relay_url=fake.url)
            link = new_pairing_code(config, book, places)["pairing_uri"]
            keys = Keys.from_code(link)
            phone = await RelayPhone.connect(link, keys=keys)
            try:
                key = await pin(app, mac, phone, keys.id, "control")
                stream = await phone.websocket("/ws/screen")
                await stream.send_json(sign(key, await stream.receive_json(), "control", "h264"))
                frame = b"private screen" * 12000
                hands.changes.put_nowait(frame)
                assert await picture(stream) == frame
                await stream.send_json({"ack": 1})
                await stream.send_json({"input": {"kind": "text", "text": "private keys"}})
                await stream.send_json({"stop": True})
                assert await stream.receive_json() == {"end": "stopped"}
                assert hands.calls[0]["codec"] == "h264"
                assert [c["input"]["text"] for c in hands.calls if "input" in c] == ["private keys"]
            finally:
                await phone.leave()
        finally:
            await relay.stop()
        assert hands.closed and fake.seen
        for _, text in fake.seen:
            packet = base64.b64decode(text, validate=True)
            assert all(word not in packet for word in (b"private screen", b"private keys", b"/ws/screen"))


async def test_only_the_mac_app_can_pin_a_key_and_only_after_review(tmp_path: Path) -> None:
    async with _running_helper(tmp_path) as (app, mac, port):
        keys, phone = await _pair_with(mac, port)
        path, body = f"/api/screen/{keys.id}", {"mode": "see"}
        try:
            assert (await phone.request("PATCH", path, json=body)).status == 403
            assert (await phone.request("POST", "/api/sure", json={"method": "PATCH", "path": path, "body": body})).status == 403
            assert (await phone.request("POST", "/api/screen/key", json={"key": "wrong"})).status == 422
            assert (await mac.patch(path, json=body)).status_code == 409
            first, second = (public(ec.generate_private_key(ec.SECP256R1())) for _ in range(2))
            assert (await phone.request("POST", "/api/screen/key", json=first)).status == 200
            with pytest.raises(Left, match="4403"):
                await phone.websocket("/ws/screen")
            assert (await mac.patch(path, json=body, headers=await decide(mac, path, "see"))).status_code == 403
            app.state.callers = Mock(problem=AsyncMock(return_value=None), is_app=Mock(return_value=True))
            app.state.callers.is_app.return_value = False
            assert (await mac.patch(path, json=body, headers=await decide(mac, path, "see"))).status_code == 403
            app.state.callers.is_app.return_value = True
            old = await decide(mac, path, "see")
            assert (await phone.request("POST", "/api/screen/key", json=second)).status == 200
            assert (await mac.patch(path, json=body, headers=old)).status_code == 409
            headers = await decide(mac, path, "see")
            assert (await mac.patch(path, json=body, headers=headers)).status_code == 200
            assert (await mac.patch(path, json=body, headers=headers)).status_code == 409
            assert (await phone.request("POST", "/api/screen/key", json=first)).status == 409
            app.state.devices.set_rights(keys.id, "answer")
            app.state.devices.set_rights(keys.id, "all")
            assert (await mac.get(path)).json() == {"prepared": False, "mode": "off"}
        finally:
            await phone.leave()


async def test_no_guest_can_use_a_paired_identity(tmp_path: Path) -> None:
    async with _running_helper(tmp_path) as (app, mac, port):
        device, phone, _ = await enabled(app, mac, port)
        try:
            send = AsyncMock()
            scope = {"type": "websocket", "path": "/ws/screen", "headers": [], "query_string": b"",
                     "guest": "guest", "phone": device, "rights": "all", "client": ("127.0.0.1", 1)}
            await app(scope, AsyncMock(return_value={"type": "websocket.connect"}), send)
            send.assert_awaited_once()
            assert send.await_args.args[0]["code"] == 4403
            assert app.state.screen.active is None
        finally:
            await phone.leave()


async def test_each_start_needs_its_own_signature(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    start = Mock(side_effect=AssertionError("must not start"))
    monkeypatch.setattr(screen_stream, "Hands", start)
    async with _running_helper(tmp_path) as (app, mac, port):
        device, phone, key = await enabled(app, mac, port)
        try:
            first = await phone.websocket("/ws/screen")
            replay = sign(key, await first.receive_json())
            first.close()
            for bad in ("replay", "control", "wrong", "incomplete"):
                stream = await phone.websocket("/ws/screen")
                challenge = await stream.receive_json()
                await stream.send_json({"replay": replay, "control": sign(key, challenge, "control"),
                                        "wrong": sign(ec.generate_private_key(ec.SECP256R1()), challenge),
                                        "incomplete": {"mode": "see"}}[bad])
                with pytest.raises(Left, match="4403"):
                    await stream.next()
            pending = await phone.websocket("/ws/screen")
            valid = sign(key, await pending.receive_json())
            assert (await mac.patch(f"/api/screen/{device}", json={"mode": "off"})).is_success
            await pending.send_json(valid)
            with pytest.raises(Left, match="4403"):
                await pending.next()
            start.assert_not_called()
            assert not (tmp_path / "screen.jsonl").exists()
        finally:
            await phone.leave()


@pytest.mark.parametrize("end", ["off", "input", "permission", "locked", "away", "hour", "lost", "disconnect", "removed", "bad_ack", "stop"])
async def test_ends_even_while_the_source_is_quiet(end: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hands = MadeUpHands(arguments=["--screen"])
    monkeypatch.setattr(screen_stream, "Hands", lambda **kw: hands)
    async with asyncio.timeout(5), _running_helper(tmp_path) as (app, mac, port):
        device, phone, key = await enabled(app, mac, port)
        try:
            stream = await phone.websocket("/ws/screen")
            await stream.send_json(sign(key, await stream.receive_json()))
            hands.changes.put_nowait(b"first")
            assert await picture(stream) == b"first"
            with pytest.raises(Left, match="4409"):
                await phone.websocket("/ws/screen")
            expected = "stopped"
            if end == "off":
                assert (await mac.patch(f"/api/screen/{device}", json={"mode": "off"})).is_success
            elif end == "input":
                await stream.send_json({"input": {"kind": "text", "text": "private"}})
                expected = "invalid"
            elif end in ("permission", "locked"):
                hands.on_event({"event": "ended", "reason": end})
                expected = end
            elif end in ("hour", "away"):
                viewer = app.state.screen.active
                if end == "hour":
                    viewer.begin -= 3601
                else:
                    viewer.sent -= 61
                expected = end
            elif end == "removed":
                assert app.state.devices.remove(device)
                assert app.state.screen.status(device)["mode"] == "off"
            elif end == "bad_ack":
                await stream.send_json({"ack": 2})
                expected = "invalid"
            elif end == "lost":
                hands.is_running = False
                expected = "unavailable"
            elif end == "disconnect":
                stream.close()
            else:
                await stream.send_json({"stop": True})
            if end not in ("disconnect", "removed"):
                assert await stream.receive_json() == {"end": expected}
            while app.state.screen.active:
                await asyncio.sleep(0.01)
            assert hands.closed and [c["do"] for c in hands.calls] == ["start", "next"]
            events = [json.loads(line) for line in (tmp_path / "screen.jsonl").read_text().splitlines()]
            assert [e.pop("event") for e in events] == ["start", "end"]
            assert events[-1].pop("reason") == expected
            for entry in events:
                assert entry.pop("at") > 0 and entry == {"device": device, "mode": "see"}
        finally:
            await phone.leave()


def test_rate_recovers_only_after_sustained_fast_delivery() -> None:
    pace = screen_stream.Pace()
    for _ in range(3):
        pace.reply(0.16)
    assert pace.level == 2
    for _ in range(23):
        pace.reply(0.03)
    pace.reply(0.09)
    pace.reply(0.03)
    assert pace.level == 2
    for _ in range(23):
        pace.reply(0.03)
    assert pace.level == 1


async def test_changed_pixels_through_the_hands_pipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(*, arguments: list[str]) -> Hands:
        source = Path(__file__).with_name("fake_screen.py")
        return Hands(program=Path(sys.executable), arguments=[str(source), *arguments])

    monkeypatch.setattr(screen_stream, "Hands", fake)
    async with asyncio.timeout(10), _running_helper(tmp_path) as (app, mac, port):
        _, phone, key = await enabled(app, mac, port)
        try:
            stream = await phone.websocket("/ws/screen")
            await stream.send_json(sign(key, await stream.receive_json()))
            samples = []
            for n in range(40):
                packet = await picture(stream)
                pixels = zlib.decompress(packet[8:])
                samples.append((time.monotonic_ns() - int.from_bytes(packet[:8], "big")) / 1_000_000)
                assert len(pixels) == WIDTH * HEIGHT * 4
                i = (WIDTH * 180 + n * 24) * 4
                assert pixels[i - 4:i + 516] == PAPER + COLOR * 128 + PAPER
                if n < 39:
                    await stream.send_json({"ack": n + 1})
            await stream.send_json({"stop": True})
            assert await stream.receive_json() == {"end": "stopped"}
            print(f"1280x720 synthetic BGRA via zlib, pipe and encrypted loopback, 40 changes in ms, "
                  f"first {samples[0]:.2f}, median {sorted(samples)[19]:.2f}, p95 {sorted(samples)[37]:.2f}, max {max(samples):.2f}")
            assert sorted(samples)[37] < 150
        finally:
            await phone.leave()


async def test_changed_picture_over_encrypted_loopback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(screen_stream, "Hands", MadeUpHands)
    async with asyncio.timeout(10), _running_helper(tmp_path) as (app, mac, port):
        _, phone, key = await enabled(app, mac, port)
        try:
            stream = await phone.websocket("/ws/screen")
            await stream.send_json(sign(key, await stream.receive_json()))
            while not (viewer := app.state.screen.active):
                await asyncio.sleep(0.001)
            intervals = []
            for n in range(1, 31):
                data = bytes([n]) * 150_000
                at = time.perf_counter()
                viewer.hands.changes.put_nowait(data)
                assert await picture(stream) == data
                intervals.append((time.perf_counter() - at) * 1000)
                if n == 1:
                    await asyncio.sleep(0.15)
                    assert len(viewer.hands.calls) == 2
                await stream.send_json({"ack": n})
            print(f"150000 bytes, loopback to reassembly in ms: p50 {sorted(intervals)[14]:.2f}, p95 {sorted(intervals)[28]:.2f}")
            assert viewer.hands.calls[2]["level"] == 1
            assert viewer.hands.calls[-1]["level"] == 0
            await asyncio.sleep(0.05)
            assert stream.frames.empty()
            await stream.send_json({"stop": True})
            assert await stream.receive_json() == {"end": "stopped"}
        finally:
            await phone.leave()


@pytest.mark.parametrize("bad", [
    None, {}, {"kind": "key", "key": "return return"}, {"kind": "tap", "at": [True, 1]}, {"kind": "right", "at": [1, 1.1]},
    {"kind": "double", "at": [1, 0], "modifiers": ["shift", "shift"]},
    {"kind": "tap", "at": [1, 0], "modifiers": ["ctrl"]}, {"kind": "tap", "at": [1, 0], "modifiers": [{}]},
    {"kind": "dragStart", "at": [1, 0], "modifiers": ["cmd"]}, {"kind": "dragMove", "at": [1, -1]},
    {"kind": "dragEnd"}, {"kind": "double", "at": [1, 1], "count": 3},
    {"kind": "scroll", "at": [0, 0], "dy": 9000}, {"kind": "drag", "at": [0, 0]},
    {"kind": "text", "text": "a\nb"}, {"kind": "text", "text": "a" * 65},
    {"kind": "key", "key": "cmd+a", "app": "other"}, {"kind": "press", "session": "s"},
])
def test_no_unbounded_or_agent_input(bad: object) -> None:
    with pytest.raises(screen_stream.End):
        screen_stream.owner_input(bad)


async def test_refusal_and_busy_do_not_end_control(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class RefusingHands(MadeUpHands):
        async def ask(self, what: str, **fields: object) -> dict:
            result = await super().ask(what, **fields)
            if what == "input":
                index = sum(c["do"] == "input" for c in self.calls)
                if index == 1:
                    return {"refused": "secure"}
                if index == 2:
                    raise HandsProblem("busy", "Timeout")
            return result

    hands = RefusingHands(arguments=["--screen"])
    monkeypatch.setattr(screen_stream, "Hands", lambda **kw: hands)
    async with asyncio.timeout(6), _running_helper(tmp_path) as (app, mac, port):
        _, handset, key = await enabled(app, mac, port, "control")
        try:
            stream = await handset.websocket("/ws/screen")
            await stream.send_json(sign(key, await stream.receive_json(), "control"))
            hands.changes.put_nowait(b"one")
            assert await picture(stream) == b"one"
            await stream.send_json({"ack": 1})
            for why in ("secure", "busy"):
                await stream.send_json({"input": {"kind": "tap", "at": [0, 0]}})
                assert await stream.receive_json() == {"refused": why}
            await stream.send_json({"input": {"kind": "tap", "at": [1, 1]}})
            hands.changes.put_nowait(b"two")
            assert await picture(stream) == b"two"
            await stream.send_json({"stop": True})
            assert await stream.receive_json() == {"end": "stopped"}
            assert sum(c["do"] == "input" for c in hands.calls) == 3
        finally:
            await handset.leave()


async def test_control_is_bound_to_its_phone_and_picture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(screen_stream, "Hands", MadeUpHands)
    async with asyncio.timeout(8), _running_helper(tmp_path) as (app, mac, port):
        device, phone, key = await enabled(app, mac, port, "control")
        _, other = await _pair_with(mac, port)
        actions = [{"kind": "tap", "at": [0.5, 0]}, {"kind": "right", "at": [1, 1]},
                   {"kind": "double", "at": [1, 0], "modifiers": ["cmd", "shift"]},
                   {"kind": "tap", "at": [0, 1], "modifiers": ["shift"]}, {"kind": "dragStart", "at": [0, 0]},
                   {"kind": "dragMove", "at": [0.5, 0]}, {"kind": "dragEnd", "at": [1, 0]},
                   {"kind": "drag", "at": [0, 1], "to": [0.75, 0]}, {"kind": "scroll", "at": [0, 0], "dy": -32},
                   {"kind": "key", "key": "shift+tab"}, {"kind": "text", "text": "private"},
                   {"kind": "text", "text": "é" * 64}]
        try:
            with pytest.raises(Left, match="4403"):
                await other.websocket("/ws/screen")
            for mode, ack in (("control", False), ("see", True), ("control", True)):
                stream = await phone.websocket("/ws/screen")
                await stream.send_json(sign(key, await stream.receive_json(), mode))
                while not (viewer := app.state.screen.active):
                    await asyncio.sleep(0.001)
                viewer.hands.changes.put_nowait(b"desktop")
                assert await picture(stream) == b"desktop"
                if ack:
                    await stream.send_json({"ack": 1})
                allowed = mode == "control" and ack
                for action in actions if allowed else actions[:1]:
                    await stream.send_json({"input": action})
                if allowed:
                    await stream.send_json({"stop": True})
                assert await stream.receive_json() == {"end": "stopped" if allowed else "invalid"}
                given = [c["input"] for c in viewer.hands.calls if c["do"] == "input"]
                assert given == (actions if allowed else [])
                if allowed:
                    limits = [c["limit"] for c in viewer.hands.calls if c["do"] == "input"]
                    assert limits[-2:] == [1.4, 4.2]
                assert viewer.hands.closed
            assert "private" not in (tmp_path / "screen.jsonl").read_text()
        finally:
            await phone.leave()
            await other.leave()

def test_no_record_is_redirected_or_blocked_by_a_pipe(tmp_path: Path) -> None:
    db = tmp_path / "db"
    db.write_bytes(b"untouched")
    path = tmp_path / "screen.jsonl"
    for make in (lambda: path.symlink_to(db), lambda: path.hardlink_to(db),
                 lambda: os.mkfifo(path, 0o600), lambda: path.write_bytes(b"broken")):
        make()
        with pytest.raises(OSError), screen_stream.journal(db):
            pytest.fail("Unsafe record")
        path.unlink()
    assert db.read_bytes() == b"untouched"


async def test_recover_an_interrupted_session_once(tmp_path: Path) -> None:
    db = tmp_path / "db"
    with screen_stream.journal(db) as fd:
        screen_stream.record(fd, "one", "see")
        screen_stream.recover_screen_record(db)
        path = tmp_path / "screen.jsonl"
        assert len(path.read_text().splitlines()) == 1
    async with _running_helper(tmp_path):
        screen_stream.recover_screen_record(db)
    start, end = [json.loads(line) for line in path.read_text().splitlines()]
    assert start["event"] == "start" and end["event"] == "end" and end["reason"] == "interrupted"
    assert start["device"] == end["device"] and start["mode"] == end["mode"]
    assert is_private(path)


async def test_cannot_capture_without_a_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hands = MadeUpHands(arguments=["--screen"])
    monkeypatch.setattr(screen_stream, "Hands", lambda **kw: hands)
    async with _running_helper(tmp_path) as (app, mac, port):
        _, phone, key = await enabled(app, mac, port)
        try:
            (tmp_path / "screen.jsonl").symlink_to(tmp_path / "db")
            stream = await phone.websocket("/ws/screen")
            await stream.send_json(sign(key, await stream.receive_json()))
            assert await stream.receive_json() == {"end": "unavailable"}
            assert hands.calls == []
        finally:
            await phone.leave()


@pytest.mark.parametrize("revoke", ["off", "downgrade", "remove", "replace"])
async def test_only_the_mac_app_can_restore_the_current_decision(tmp_path: Path, revoke: str) -> None:
    restore = "/api/screen/restore"
    async with _running_helper(tmp_path) as (app, mac, port):
        keys, handset = await _pair_with(mac, port)
        app.state.callers = Mock(problem=AsyncMock(return_value=None), is_app=Mock(return_value=True))
        key = ec.generate_private_key(ec.SECP256R1())
        path = f"/api/screen/{keys.id}"
        try:
            assert (await handset.request("POST", "/api/screen/key", json=public(key))).status == 200
            reply = await mac.patch(path, json={"mode": "control"}, headers=await decide(mac, path, "control"))
            saved = reply.json()["decision"]
            assert saved["key"] == public(key)["key"] and saved["device"] == keys.id
            assert saved["when"] > 0 and saved["mode"] == "control"
            assert (await handset.request("POST", restore, json=saved)).status == 403
            assert saved["key"] not in json.dumps(app.state.config.devices)
        finally:
            await handset.leave()
    async with _running_helper(tmp_path) as (app, mac, port):
        assert (await mac.get(path)).json() == {"mode": "off", "prepared": False}
        assert (await mac.post(restore, json=saved)).status_code == 403
        app.state.callers = Mock(problem=AsyncMock(return_value=None), is_app=Mock(return_value=False))
        assert (await mac.post(restore, json=saved)).status_code == 403
        app.state.callers.is_app.return_value = True
        assert (await mac.post(restore, json={**saved, "key": "wrong"})).status_code == 422
        assert (await mac.post(restore, json=saved)).json() == {"kept": True}
        grant = app.state.screen.grants[keys.id]
        assert grant.key == key.public_key() and grant.mode == "control"
        assert (await mac.post(restore, json=saved)).json() == {"kept": True}
        assert app.state.screen.grants[keys.id] is grant
        if revoke == "off":
            assert (await mac.patch(path, json={"mode": "off"})).is_success
        elif revoke == "downgrade":
            app.state.devices.set_rights(keys.id, "look")
            app.state.devices.set_rights(keys.id, "all")
        elif revoke == "replace":
            assert (await mac.patch(path, json={"mode": "see"}, headers=await decide(mac, path, "see"))).is_success
        else:
            assert app.state.devices.remove(keys.id)
        assert grant.revoked.is_set()
    async with _running_helper(tmp_path) as (app, mac, _):
        app.state.callers = Mock(problem=AsyncMock(return_value=None), is_app=Mock(return_value=True))
        assert (await mac.post(restore, json=saved)).json() == {"kept": False}
        assert (await mac.get(path)).json() == {"mode": "off", "prepared": False}
