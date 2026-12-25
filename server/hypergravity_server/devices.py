"""One invitation per scan, one revocable Noise key per phone."""

from __future__ import annotations

import base64
import secrets
import time
from collections.abc import Callable

from .config import ConfigError, ServerConfig, update_saved_config
from .db import utc_now
from .noise import identity


def encode(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).rstrip(b"=").decode("ascii")


class Devices:
    """All changes, including connection registration, run on the helper event loop."""

    def __init__(self, config: ServerConfig) -> None:
        self.config = config
        self._pending: dict[str, tuple[bytes, float]] = {}
        self._active: dict[str, set[Callable[[], None]]] = {}
        self._saved: dict[str, float] = {}
        for device_id, record in config.devices.items():
            if not isinstance(record, dict) or not all(
                isinstance(record.get(k), str) for k in ("name", "key", "last_seen")
            ):
                raise ConfigError("Invalid device record.")
            self.lookup(device_id)

    def invite(self) -> str:
        now = time.monotonic()
        self._pending = {k: v for k, v in self._pending.items() if v[1] > now}
        if len(self._pending) >= 16:
            del self._pending[next(iter(self._pending))]
        invitation = secrets.token_bytes(32)
        self._pending[identity(invitation).hex()] = (invitation, now + 600)
        return encode(invitation)

    def lookup(self, device_id: str) -> bytes:
        if device_id in self._pending:
            key, expires = self._pending[device_id]
            if expires > time.monotonic():
                return key
        device = self.config.devices.get(device_id)
        if device is None:
            raise ValueError("Unknown device")
        key = base64.urlsafe_b64decode(device["key"] + "=")
        if len(key) != 32 or identity(key).hex() != device_id:
            raise ConfigError("Invalid device key.")
        return key

    def _save(self, records: dict[str, dict[str, str]]) -> None:
        update_saved_config({"devices": records})
        self.config.devices = records

    def enroll(self, invitation_id: str, name: str) -> bytes:
        # An authenticated first transport message proves possession after the fresh response.
        if invitation_id not in self._pending:
            raise ValueError("Invitation already used")
        self.lookup(invitation_id)
        if not name.isprintable() or not name.strip() or len(name) > 80:
            raise ValueError("Invalid phone name")
        key = secrets.token_bytes(32)
        device_id = identity(key).hex()
        record = {"name": name.strip(), "key": encode(key), "last_seen": utc_now()}
        self._save({**self.config.devices, device_id: record})
        del self._pending[invitation_id]
        return key

    def attach(self, device_id: str, close: Callable[[], None]) -> None:
        self.seen(device_id)
        self._active.setdefault(device_id, set()).add(close)

    def seen(self, device_id: str) -> None:
        record = self.config.devices.get(device_id)
        if record is None:
            raise ValueError("Unpaired phone")
        now = time.monotonic()
        record["last_seen"] = utc_now()
        if now - self._saved.get(device_id, -60) >= 60:
            self._save(self.config.devices)
            self._saved[device_id] = now

    def detach(self, device_id: str, close: Callable[[], None]) -> None:
        active = self._active.get(device_id)
        if active is not None:
            active.discard(close)
            if not active:
                del self._active[device_id]

    def summary(self) -> list[dict[str, object]]:
        return [
            {"id": key, "name": row["name"], "last_seen": row["last_seen"],
             "connected": key in self._active}
            for key, row in self.config.devices.items()
        ]

    def revoke(self, device_id: str) -> bool:
        if device_id not in self.config.devices:
            return False
        self._save({k: v for k, v in self.config.devices.items() if k != device_id})
        self._disconnect(device_id)
        return True

    def _disconnect(self, device_id: str) -> None:
        self._saved.pop(device_id, None)
        for close in self._active.pop(device_id, set()):
            close()

    def disconnect_all(self) -> None:
        self._pending.clear()
        for device_id in list(self._active):
            self._disconnect(device_id)
