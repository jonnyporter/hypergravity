"""A desktop using an ephemeral loopback API advertises only its paired-device port."""

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from hypergravity_server import paired_lan
from hypergravity_server.config import DEFAULT_PORT, decode_key, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.main import create_app
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket


async def test_separate_local_and_device_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    cfg = load_or_create_config()
    cfg.port = 51001
    cfg.default_workspace = str(tmp_path)
    active = []
    address = "192.168.1.24"  # Same fictional address as the pairing prompt.

    def bind(host, port, *, check_loopback):
        assert host == address and port == DEFAULT_PORT and check_loopback is False
        # Exercise the real encrypted server without opening the test to other computers.
        active.append(free_socket())
        return active[-1]

    monkeypatch.setattr(paired_lan, "get_lan_ip", lambda **kw: address)
    monkeypatch.setattr(paired_lan, "open_listening_socket", bind)
    app = create_app(config=cfg, db=Database(tmp_path / "test.db"), paired_lan=True,
                     enable_mdns=False, enable_wormhole=False)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 42000))
        async with httpx.AsyncClient(transport=transport, base_url="http://local",
                                     headers={"Authorization": f"Bearer {cfg.token}"}) as local:
            assert not active
            assert not (await local.get("/api/pairing")).json()["lan_url"]
            pair = await local.post("/api/pairing", json={"kind": "mac", "rights": "all"})
            assert pair.status_code == 200
            info = parse_qs(urlsplit(pair.json()["pairing_uri"]).query)
            assert info["lan"] == [f"http://{address}:{DEFAULT_PORT}"] and cfg.port == 51001
            assert len(active) == 1
            await local.delete("/api/pairing")
            assert active[0].fileno() == -1
            for address in ("0.0.0.0", "127.0.0.1", "203.0.113.1", "invalid", "8.8.8.8"):
                assert not await app.state.paired_lan.refresh(inviting=True)
            address = "10.1.2.3"
            second = await local.post("/api/pairing", json={"kind": "mac", "rights": "all"})
            info = parse_qs(urlsplit(second.json()["pairing_uri"]).query)
            keys = Keys(decode_key(info["mac"][0]), decode_key(info["invite"][0]))
            peer = await DoorPhone.connect(keys, active[-1].getsockname()[1])
            try:
                assert (await peer.get("/api/devices/me")).json()["rights"] == "all"
                await local.delete("/api/pairing")
                assert active[-1].fileno() != -1
            finally:
                await peer.leave()
            for row in app.state.devices.summary():
                app.state.devices.remove(row["id"])
            await app.state.paired_lan.refresh()
            assert active[-1].fileno() == -1
