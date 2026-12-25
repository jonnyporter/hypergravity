import base64
import json
from pathlib import Path

import pytest

from hypergravity_server import config, devices
from hypergravity_server.config import ConfigError, load_or_create_config
from hypergravity_server.devices import Devices, encode
from hypergravity_server.noise import identity


def invitation(book: Devices) -> str:
    return identity(base64.urlsafe_b64decode(book.invite() + "=")).hex()


def test_one_scan_per_phone_and_atomic_revocation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.json"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(path))
    book = Devices(load_or_create_config())
    first = invitation(book)
    with pytest.raises(ValueError):
        book.attach(first, lambda: None)
    a = book.enroll(first, "Phone A")
    with pytest.raises(ValueError):
        book.enroll(first, "Copy")
    b = book.enroll(invitation(book), "Phone B")
    book = Devices(load_or_create_config())
    closed = []
    for name, key in (("direct", a), ("relay", a), ("other", b)):
        book.attach(identity(key).hex(), lambda name=name: closed.append(name))
    assert [v["name"] for v in book.summary()] == ["Phone A", "Phone B"]
    assert all(v["connected"] and v["last_seen"] for v in book.summary())
    assert encode(a) not in json.dumps(book.summary())
    with monkeypatch.context() as patch:
        def fail(*args: object) -> None:
            raise OSError
        patch.setattr(devices, "update_saved_config", fail)
        with pytest.raises(OSError):
            book.revoke(identity(a).hex())
        assert not closed
    assert book.revoke(identity(a).hex())
    assert sorted(closed) == ["direct", "relay"]
    again = Devices(load_or_create_config())
    with pytest.raises(ValueError):
        again.lookup(identity(a).hex())
    assert again.lookup(identity(b).hex()) == b
    assert path.stat().st_mode & 0o777 == 0o600
    code = invitation(book)
    with monkeypatch.context() as patch:
        now = devices.time.monotonic()
        patch.setattr(devices.time, "monotonic", lambda: now + 601)
        with pytest.raises(ValueError):
            book.enroll(code, "Too late")


def test_sealed_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.json"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(path))
    monkeypatch.setattr(config, "_owner", None)
    old = load_or_create_config()
    config.set_owner_key(bytes(range(32)))
    cfg = load_or_create_config()
    assert cfg.token != old.token
    assert cfg.server_id == old.server_id
    book = Devices(cfg)
    phone = book.enroll(invitation(book), "A phone")
    config.update_saved_config({"port": 45168})
    assert load_or_create_config().port == 45168
    assert Devices(load_or_create_config()).lookup(identity(phone).hex()) == phone
    for secret in (old.token, cfg.token, cfg.wormhole_key_b64, cfg.wormhole_host_secret, encode(phone)):
        assert secret not in path.read_text()
    config.rotate_pairing_secrets(cfg)
    assert load_or_create_config().devices == {}
    disk = path.read_bytes()
    monkeypatch.setattr(config, "_owner", None)
    with pytest.raises(ConfigError):
        load_or_create_config()
    config.set_owner_key(bytes(32))
    with pytest.raises(ConfigError):
        load_or_create_config()
    assert disk == path.read_bytes()
