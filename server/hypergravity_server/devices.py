"""The phones of this Mac: who may come in, with which keys, and who is here now.

A phone makes its own key pair, and only the public half comes to the Mac. So whoever reads the
settings file still cannot come in as a phone.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import secrets
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Protocol

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from .clients import route_of
from .config import ConfigError, ServerConfig, decode_key, encode_key, update_saved_config
from .db import utc_now
from .noise import KEY, TAG, Channel, NoiseError, Responder, public
from .rights import (
    ALL,
    DEFAULT_DEVICE_KIND,
    DEFAULT_DEVICE_RIGHTS,
    LOOK,
    RIGHTS_RANK,
    VALID_DEVICE_KINDS,
    VALID_DEVICE_RIGHTS,
)

logger = logging.getLogger("hypergravity.devices")

VERSION = b"HG3"
ID = 16
HELLO_SIZE = len(VERSION) + KEY + (KEY + TAG) + (ID + TAG)

INVITATION_SECONDS = 600
MAX_INVITATIONS = 16
MAX_CONNECTIONS_PER_PHONE = 8
MAX_CONNECTIONS_PER_GUEST = 4
MAX_TOTAL_GUEST_CONNECTIONS = 8
GUEST_PREFIX = "guest:"
# How old the time in the settings file may get while a phone comes and goes.
SAVE_AFTER_SECONDS = 300


class NotKnown(Exception):
    """The message was meant for this Mac, but no phone and no invitation goes with it."""


class Connection(Protocol):
    device: str
    address: str

    def end(self) -> None: ...


@dataclass(frozen=True)
class Guest:
    """Whoever said hello. Nothing is sure about them before their next packet opens."""

    phone: bytes
    secret: bytes
    answer: bytes
    channel: Channel
    guest_id: str | None = None


def secret_id(secret: bytes) -> bytes:
    """Names a secret without giving it away."""
    return hashlib.sha256(b"HG3 secret" + secret).digest()[:ID]


def device_id(phone: bytes) -> str:
    return hashlib.sha256(phone).hexdigest()[:16]


def _said(about: dict[str, Any], name: str, otherwise: str) -> str:
    """Words from a phone, fit to be shown."""
    raw = about.get(name)
    words = re.sub(r"\s+", " ", raw).strip() if isinstance(raw, str) else ""
    return "".join(c for c in words if c.isprintable())[:60].strip() or otherwise


def _device_kind(record: dict[str, Any]) -> str:
    kind = record.get("kind")
    return kind if isinstance(kind, str) and kind in VALID_DEVICE_KINDS else DEFAULT_DEVICE_KIND


def _device_rights(record: dict[str, Any]) -> str | None:
    if "rights" not in record:
        return DEFAULT_DEVICE_RIGHTS
    rights = record["rights"]
    return rights if isinstance(rights, str) and rights in VALID_DEVICE_RIGHTS else None


def _device_allow_terminal(record: dict[str, Any]) -> bool:
    return record.get("allow_terminal") is True and _device_rights(record) == ALL


class Devices:
    """Everything here runs on the event loop of the helper, so nothing comes in between."""

    def __init__(self, config: ServerConfig) -> None:
        self._config = config
        self._invitations: dict[bytes, tuple[bytes, float, str, str]] = {}
        self._here: dict[str, list[Connection]] = {}
        self._guests: dict[str, list[Connection]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._saved_at = time.monotonic()
        self.on_remove: Callable[[str], None] = lambda name: None
        self.on_change: Callable[[str], None] = lambda name: None
        self.on_rights_downgraded: Callable[[str], None] = lambda name: None
        self.on_screen_revoke: Callable[[str], None] = lambda name: None
        self.on_terminal_revoke: Callable[[str], None] = lambda name: None
        self.on_push_status: Callable[[], set[str]] = set
        self.guest_check: Callable[[bytes], tuple[str, bytes] | None] = lambda payload: None
        self.guest_verify: Callable[[str, bytes, dict[str, Any]], bool] = (
            lambda guest_id, secret, about: False
        )

    # ------------------------------------------------------------ coming in

    @property
    def _key(self) -> X25519PrivateKey:
        return X25519PrivateKey.from_private_bytes(decode_key(self._config.mac_key))

    @property
    def public_key(self) -> str:
        return encode_key(public(self._key))

    def invite(self, *, kind: str = DEFAULT_DEVICE_KIND, rights: str | None = None) -> str:
        """A secret for one device. It goes into the pairing code and nowhere else."""
        if kind not in VALID_DEVICE_KINDS:
            raise ValueError(f"Invalid device kind: {kind!r}")
        if rights is None:
            rights = DEFAULT_DEVICE_RIGHTS if kind == DEFAULT_DEVICE_KIND else LOOK
        if rights not in VALID_DEVICE_RIGHTS:
            raise ValueError(f"Invalid device rights: {rights!r}")
        now = time.monotonic()
        self._invitations = {name: kept for name, kept in self._invitations.items() if kept[1] > now}
        while len(self._invitations) >= MAX_INVITATIONS:
            del self._invitations[next(iter(self._invitations))]
        secret = secrets.token_bytes(KEY)
        self._invitations[secret_id(secret)] = secret, now + INVITATION_SECONDS, kind, rights
        return encode_key(secret)

    @property
    def has_invitations(self) -> bool:
        now = time.monotonic()
        return any(kept[1] > now for kept in self._invitations.values())

    def forget_invitations(self) -> None:
        self._invitations.clear()

    def _invited(self, name: bytes) -> tuple[bytes, str, str] | None:
        entry = self._invitations.get(name)
        if entry is None or entry[1] <= time.monotonic():
            return None
        return entry[0], entry[2], entry[3]

    def meet(self, hello: bytes) -> Guest:
        """Reads a first message. A stranger, who does not know the key of this Mac, is a
        `NoiseError`. Nothing is remembered here, since anybody can send the same bytes again."""
        if len(hello) != HELLO_SIZE or not hello.startswith(VERSION):
            raise NoiseError("Not a first message")
        noise = Responder(self._key, VERSION, hello[len(VERSION) :])
        record = self._config.devices.get(device_id(noise.phone))
        guest_id: str | None = None
        if record is None:
            invited = self._invited(noise.payload)
            if invited is not None:
                secret = invited[0]
            else:
                matched = self.guest_check(noise.payload)
                if matched is None:
                    secret = None
                else:
                    guest_id, secret = matched
        else:
            if _device_rights(record) is None:
                raise NotKnown
            secret = decode_key(record["secret"])
            if record["key"] != encode_key(noise.phone) or secret_id(secret) != noise.payload:
                secret = None
        if secret is None:
            raise NotKnown
        answer, channel = noise.answer(secret, public(self._key))
        return Guest(noise.phone, secret, answer, channel, guest_id=guest_id)

    def welcome(self, guest: Guest, about: dict[str, Any], connection: Connection) -> None:
        """The guest has shown that they hold the key. A new device is written down now, with the
        secret, kind, and rights bound to its invitation, which nobody can use a second time."""
        if guest.guest_id is not None:
            if not self.guest_verify(guest.guest_id, guest.secret, about):
                raise NotKnown
            # Guests stay in a separate map and never touch config.devices or invitations.
            connection.device = f"{GUEST_PREFIX}{guest.guest_id}"
            here = self._guests.setdefault(guest.guest_id, [])
            here.append(connection)
            while len(here) > MAX_CONNECTIONS_PER_GUEST:
                here[0].end()
            while sum(len(conns) for conns in self._guests.values()) > MAX_TOTAL_GUEST_CONNECTIONS:
                self._evict_oldest_guest(keep=connection)
            return
        name, invitation, now = device_id(guest.phone), secret_id(guest.secret), utc_now()
        before = self._config.devices.get(name)
        # Asked again: since the first message the device may have been removed, or somebody else
        # may have used the invitation.
        if before is None:
            invited = self._invited(invitation)
            if invited is None or invited[0] != guest.secret:
                raise NotKnown
            _, kind, rights = invited
        else:
            secret = decode_key(before["secret"])
            saved_rights = _device_rights(before)
            if secret != guest.secret or saved_rights is None:
                raise NotKnown
            kind, rights = _device_kind(before), saved_rights
        default_name = "Computer" if kind == "mac" else "iPhone"  # words: draft
        record = {
            **(before or {"key": encode_key(guest.phone), "secret": encode_key(guest.secret), "paired_at": now}),
            "name": _said(about, "name", default_name),
            "model": _said(about, "model", ""),
            "app": _said(about, "app", ""),
            "kind": kind,
            "rights": rights,
            "allow_terminal": bool(before.get("allow_terminal") is True) if before is not None and rights == ALL else False,
            "last_seen": now,
        }
        is_new = (
            before is None
            or any(before.get(key) != record[key] for key in ("name", "model", "app"))
            or any(key in before and before.get(key) != record[key] for key in ("kind", "rights"))
            or ("allow_terminal" in before and before.get("allow_terminal") is not record["allow_terminal"])
        )
        self._keep({**self._config.devices, name: record}, at_once=is_new)
        self._invitations.pop(invitation, None)
        connection.device = name
        here = self._here.setdefault(name, [])
        here.append(connection)
        while len(here) > MAX_CONNECTIONS_PER_PHONE:
            here[0].end()

    def _keep(self, devices: dict[str, dict[str, Any]], *, at_once: bool) -> None:
        """Into the file first, so that it never knows less than a phone was told. The time a phone
        was last here can wait, and a full disk keeps no phone out because of it."""
        if at_once or time.monotonic() - self._saved_at > SAVE_AFTER_SECONDS:
            try:
                update_saved_config({"devices": devices, "before": None if devices else self._config.before})
                self._saved_at = time.monotonic()
            except (OSError, ConfigError):
                if at_once:
                    raise
                logger.warning("Couldn't save when a phone was here", exc_info=True)
        self._config.devices = devices
        self._config.before = None if devices else self._config.before

    # ------------------------------------------------------- being here, leaving

    def gone(self, connection: Connection) -> None:
        if connection.device.startswith(GUEST_PREFIX):
            gid = connection.device.removeprefix(GUEST_PREFIX)
            here = self._guests.get(gid)
            if here is None or connection not in here:
                return
            here.remove(connection)
            if not here:
                del self._guests[gid]
            return
        here = self._here.get(connection.device)
        if here is None or connection not in here:
            return
        here.remove(connection)
        if not here:
            del self._here[connection.device]
        if (record := self._config.devices.get(connection.device)) is not None:
            left = {**record, "last_seen": utc_now()}
            self._keep({**self._config.devices, connection.device: left}, at_once=False)

    def is_guest_connected(self, guest_id: str) -> bool:
        return bool(self._guests.get(guest_id))

    def end_guest(self, guest_id: str) -> None:
        for connection in list(self._guests.get(guest_id, [])):
            connection.end()

    def _evict_oldest_guest(self, *, keep: Connection) -> None:
        for conns in list(self._guests.values()):
            for conn in list(conns):
                if conn is not keep:
                    conn.end()
                    return

    def kind_of(self, name: str) -> str | None:
        record = self._config.devices.get(name)
        return _device_kind(record) if record is not None else None

    def rights_of(self, name: str) -> str | None:
        record = self._config.devices.get(name)
        return _device_rights(record) if record is not None else None

    def screen_epoch(self, name: str) -> str | None:
        return self._config.devices.get(name, {}).get("screen_epoch")

    def change_screen_epoch(self, name: str) -> str:
        """A revocation stamp only. The decision and its key live in the Mac app."""
        epoch = secrets.token_hex(16)
        updated = {**self._config.devices[name], "screen_epoch": epoch}
        self._keep({**self._config.devices, name: updated}, at_once=True)
        return epoch

    def allows_terminal(self, name: str) -> bool:
        record = self._config.devices.get(name)
        return _device_allow_terminal(record) if record is not None else False

    def describe(self, name: str) -> dict[str, Any] | None:
        record = self._config.devices.get(name)
        if record is None:
            return None
        return {
            "id": name,
            "kind": _device_kind(record),
            "rights": _device_rights(record),
        }

    def _row(self, name: str, record: dict[str, Any], push_ids: set[str]) -> dict[str, Any]:
        here = self._here.get(name, [])
        return {
            "id": name,
            **{key: record.get(key) for key in ("name", "model", "app", "paired_at")},
            "kind": _device_kind(record),
            "rights": _device_rights(record),
            "allow_terminal": _device_allow_terminal(record),
            "last_seen": utc_now() if here else record["last_seen"],
            "connected": bool(here),
            # "lan", "tailscale" or "relay", as in the list of clients.
            "route": route_of(here[-1].address) if here else None,
            "has_push": name in push_ids,
        }

    def set_rights(self, name: str, rights: str, *, allow_terminal: bool | None = None) -> dict[str, Any] | None:
        """Persist new rights for a paired device, closing open connections on downgrade."""
        if rights not in VALID_DEVICE_RIGHTS:
            raise ValueError(f"Invalid device rights: {rights!r}")
        record = self._config.devices.get(name)
        if record is None:
            return None
        old_rights = _device_rights(record)
        old_terminal = _device_allow_terminal(record)
        if allow_terminal is not None and (not isinstance(allow_terminal, bool) or (allow_terminal and rights != ALL)):
            raise ValueError("Terminal access needs full rights.")
        new_terminal = (old_terminal if allow_terminal is None else allow_terminal) and rights == ALL
        updated = {**record, "kind": _device_kind(record), "rights": rights, "allow_terminal": new_terminal}
        if rights != ALL or old_rights != ALL:
            updated.pop("screen_epoch", None)
        changed = (
            record.get("rights") != rights
            or "kind" not in record
            or record.get("allow_terminal") is not new_terminal
        )
        if changed:
            self._keep({**self._config.devices, name: updated}, at_once=True)
        # Close active sockets when rights drop or when repairing an invalid saved value.
        if old_rights is None or RIGHTS_RANK[rights] < RIGHTS_RANK[old_rights]:
            self.on_screen_revoke(name)
            self._end(name)
        if rights == "look" and old_rights != "look":
            self.on_rights_downgraded(name)
        if old_terminal and not new_terminal:
            self.on_terminal_revoke(name)
        if old_rights != rights or old_terminal != new_terminal:
            self.on_change(name)
        return self._row(name, self._config.devices[name], self.on_push_status())

    def set_allow_terminal(self, name: str, allow_terminal: bool) -> dict[str, Any] | None:
        """Persist phone terminal access; turning it off fires `on_terminal_revoke` without dropping pairing."""
        if not isinstance(allow_terminal, bool):
            raise ValueError("allow_terminal must be a boolean")
        record = self._config.devices.get(name)
        if record is None:
            return None
        if allow_terminal and _device_rights(record) != ALL:
            raise ValueError("Terminal access needs full rights.")
        old_terminal = _device_allow_terminal(record)
        updated = {**record, "allow_terminal": allow_terminal}
        if record.get("allow_terminal") is not allow_terminal:
            self._keep({**self._config.devices, name: updated}, at_once=True)
        if old_terminal and not allow_terminal:
            self.on_terminal_revoke(name)
        if old_terminal != allow_terminal:
            self.on_change(name)
        return self._row(name, self._config.devices[name], self.on_push_status())

    def summary(self) -> list[dict[str, Any]]:
        """For the list of phones, the one that was here last first."""
        push_ids = self.on_push_status()
        rows = [self._row(name, record, push_ids) for name, record in self._config.devices.items()]
        return sorted(rows, key=lambda row: row["last_seen"], reverse=True)

    def remove(self, name: str) -> bool:
        """The phone cannot come back, and its connections have ended when this returns."""
        if name not in self._config.devices:
            return False
        was_terminal = _device_allow_terminal(self._config.devices[name])
        self._keep({k: v for k, v in self._config.devices.items() if k != name}, at_once=True)
        self.on_screen_revoke(name)
        self._end(name)
        if was_terminal:
            self.on_terminal_revoke(name)
        self.on_remove(name)
        return True

    def _end(self, name: str) -> None:
        for connection in list(self._here.get(name, [])):
            connection.end()

    def end_all(self) -> None:
        """Every connection, and every invitation that was not used."""
        self.forget_invitations()
        for name in list(self._here):
            self._end(name)
        for gid in list(self._guests):
            self.end_guest(gid)

    # ------------------------------------------------------------------- work

    def run(self, work: Coroutine[Any, Any, None]) -> None:
        """What a phone asked for goes on without the phone, up to its end."""
        task = asyncio.get_running_loop().create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self, seconds: float = 2.0) -> None:
        self.end_all()
        if self._tasks:
            _, late = await asyncio.wait(self._tasks, timeout=seconds)
            for task in late:
                task.cancel()
            if late:
                await asyncio.wait(late, timeout=seconds)
