"""The way in from far away: one connection to the relay, and the phones that meet this Mac there.

The relay passes on text without reading it. Every packet of the channel goes through it as
base64, so it sees sizes and times, and can cut a connection, but not more than that.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import ssl
import time
from collections import deque
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx
import websockets
import websockets.asyncio.client
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from starlette.types import ASGIApp

from .channel import MAX_UNREAD, Phone
from .clients import RELAY_HOST
from .config import ServerConfig, decode_key, derive_key, encode_key
from .devices import GUEST_PREFIX, MAX_TOTAL_GUEST_CONNECTIONS, Devices
from .noise import KEY, public

logger = logging.getLogger("hypergravity.relay")

PING = '{"type":"wormhole_ping"}'
PING_SECONDS = 25.0
SOCKET_PING_SECONDS = 20.0
FIRST_PAUSE, LONGEST_PAUSE = 1.0, 30.0
# Delay before probing GET /health so short-lived or superseded sockets do not issue an extra request.
HEALTH_PROBE_DELAY = 0.2
HEALTH_PROBE_TIMEOUT = 5.0
# A packet of the channel in base64 or a sealed web message envelope, and what the relay writes around it.
MAX_MESSAGE = 163_840
MAX_WAITING_BYTES = 1024 * 1024
MAX_PEERS = 16
MAX_HOOK_IDS = 100
MAX_HOOK_DELIVERY_ID = 128
_HOOK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PROOF_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
# The way through the relay is longer than the one at home.
GREETING_SECONDS = 15.0

HOST_REPLACED = 4009


def _host_pub_from_mac_key(mac_key: str) -> str | None:
    try:
        raw = decode_key(mac_key)
    except ValueError:
        return None
    if len(raw) != KEY:
        return None
    return encode_key(public(X25519PrivateKey.from_private_bytes(raw)))


def _valid_delivery_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_HOOK_DELIVERY_ID
        and all(0x21 <= ord(ch) <= 0x7E for ch in value)
    )


class _WithoutRedirects(websockets.asyncio.client.connect):
    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


def _relay_ssl_context(address: str) -> ssl.SSLContext | None:
    """Use certifi CA bundle when available for wss:// so Windows/standalone Python trusts Cloudflare."""
    if not address.startswith("wss://"):
        return None
    try:
        import certifi
    except ImportError:
        return None
    try:
        return ssl.create_default_context(cafile=certifi.where())
    except OSError:
        return None


def room_address(relay: str, room: str) -> str:
    parts = urlsplit(relay)
    return f"{'wss' if parts.scheme == 'https' else 'ws'}://{parts.netloc}/v1/wormhole/{room}"


def resolve_push_url(relay_url: str | None, room_id: str) -> tuple[str | None, str | None]:
    """Return `(push_endpoint, health_url)`, honoring `HYPERGRAVITY_PUSH_URL` for tests."""
    override = os.environ.get("HYPERGRAVITY_PUSH_URL", "").strip()
    if override:
        parts = urlsplit(override)
        base = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None
        health = f"{base}/health" if base else None
        if parts.path in ("", "/"):
            return f"{override.rstrip('/')}/v1/push/{room_id}", health
        return override, health
    if not relay_url:
        return None, None
    base = relay_url.rstrip("/")
    return f"{base}/v1/push/{room_id}", f"{base}/health"


def guest_proof_url(
    relay_url: str | None, room_id: str, proof_hash: str | None = None
) -> str | None:
    if not relay_url:
        return None
    base = f"{relay_url.rstrip('/')}/v1/guests/{room_id}"
    return f"{base}/{proof_hash}" if proof_hash is not None else base


class Room:
    """A place at the relay that this Mac holds open, and what comes to it there."""

    def __init__(
        self,
        url: str,
        name: str,
        host_secret: str,
        client_proof: str,
        *,
        host_pub: str | None = None,
    ) -> None:
        self._address = room_address(url, name)
        host = derive_key(decode_key(host_secret), f"hypergravity-wormhole-host-v1:{name}")
        self._headers = {
            "X-Wormhole-Role": "host",
            "X-Wormhole-Host-Auth": encode_key(host),
            "X-Wormhole-Client-Auth": client_proof,
        }
        if host_pub:
            self._headers["X-Wormhole-Host-Pub"] = host_pub
        self.host_pub = host_pub
        self.connected = False
        # Why it does not try again: another helper has the room, or the relay knows other proofs.
        self.parked_reason: str | None = None
        self._outgoing: deque[str] = deque()
        self._waiting_bytes = 0
        self._news, self._has_room = asyncio.Event(), asyncio.Event()
        self._wake = asyncio.Event()
        self._gen_event = asyncio.Event()
        self._connect_gen = 0
        self._task: asyncio.Task[None] | None = None
        self._socket: Any = None

    # What a room is for.

    def came(self, peer: str, text: str) -> None:
        raise NotImplementedError

    def came_with_role(self, peer: str, text: str, role: str | None) -> None:
        self.came(peer, text)

    def left(self, peer: str) -> None:
        raise NotImplementedError

    def hook(self, delivery_id: str, box: str) -> None:
        """A sealed web message arrived from the relay."""

    def all_left(self) -> None:
        """The line to the relay has ended, and with it every phone."""

    @property
    def is_over(self) -> bool:
        """Nobody needs this room any more."""
        return False

    @property
    def host_auth(self) -> str:
        return self._headers["X-Wormhole-Host-Auth"]

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._stay(), name="hg-relay")

    async def stop(self) -> None:
        self._wake.set()
        if self._task is not None:
            self._task.cancel()
            self._gen_event.set()
            await asyncio.gather(self._task, return_exceptions=True)

    async def reconnect(self, timeout: float = 10.0) -> bool:
        """Reconnect the host socket immediately to rebind room state, waiting until connected."""
        if self.parked_reason is not None or self.is_over or self._task is None or self._task.done():
            return False
        target = self._connect_gen + 1
        self._wake.set()
        if self.connected and self._socket is not None:
            try:
                await self._socket.close()
            except Exception:
                try:
                    self._socket.transport.abort()
                except Exception:
                    pass
        deadline = time.monotonic() + timeout
        while self._connect_gen < target:
            remaining = deadline - time.monotonic()
            if (
                remaining <= 0
                or self.parked_reason is not None
                or self.is_over
                or self._task is None
                or self._task.done()
            ):
                return False
            self._gen_event.clear()
            if (
                self._connect_gen >= target
                or self.parked_reason is not None
                or self.is_over
                or self._task is None
                or self._task.done()
            ):
                break
            try:
                await asyncio.wait_for(self._gen_event.wait(), timeout=remaining)
            except TimeoutError:
                return False
        return self.connected and self._connect_gen >= target

    # ---------------------------------------------------------------- the line

    def tell(self, peer: str, text: str) -> None:
        self._put(json.dumps({"type": "wormhole_frame", "peer_id": peer, "envelope": text}))

    def send_hooks(self, hook_ids: Sequence[str], paused: bool) -> bool:
        """Register active hook IDs and pause state with the relay over the host socket."""
        if not self.connected:
            return False
        seen: set[str] = set()
        clean_ids: list[str] = []
        for item in hook_ids:
            if isinstance(item, str) and _HOOK_ID_RE.fullmatch(item) and item not in seen:
                seen.add(item)
                clean_ids.append(item)
                if len(clean_ids) >= MAX_HOOK_IDS:
                    break
        self._put(
            json.dumps(
                {"type": "wormhole_hooks", "hook_ids": clean_ids, "paused": bool(paused)}
            )
        )
        return True

    def _put(self, text: str) -> None:
        if self.connected:
            self._outgoing.append(text)
            self._waiting_bytes += len(text)
            self._news.set()
            if self._waiting_bytes > MAX_UNREAD:
                self._socket.transport.abort()  # The relay only writes and never reads.

    async def room(self) -> None:
        while self.connected and self._waiting_bytes > MAX_WAITING_BYTES:
            self._has_room.clear()
            await self._has_room.wait()

    async def _write(self, socket: Any) -> None:
        while True:
            while not self._outgoing:
                self._news.clear()
                await self._news.wait()
            text = self._outgoing.popleft()
            await socket.send(text)
            self._waiting_bytes -= len(text)
            self._has_room.set()

    async def _ping(self) -> None:
        while not self.is_over:
            await asyncio.sleep(PING_SECONDS)
            self._put(PING)
        self._socket.transport.abort()

    def _heard(self, raw: str | bytes) -> None:
        try:
            told = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(told, dict):
            return
        what = told.get("type")
        if what == "wormhole_hook":
            delivery_id, box = told.get("delivery_id"), told.get("box")
            if _valid_delivery_id(delivery_id) and isinstance(box, str) and 0 < len(box) <= MAX_MESSAGE:
                self.hook(delivery_id, box)
            return
        peer, text = told.get("peer_id"), told.get("envelope")
        if not isinstance(peer, str) or not 0 < len(peer) <= 64:
            return
        role = told.get("role")
        role_str = role if isinstance(role, str) else None
        if what == "wormhole_peer" and told.get("online") is False:
            self.left(peer)
        elif what == "wormhole_frame" and isinstance(text, str):
            self.came_with_role(peer, text, role_str)

    # ------------------------------------------------------------- staying there

    async def _stay(self) -> None:
        pause = FIRST_PAUSE
        try:
            while self.parked_reason is None and not self.is_over:
                began = time.monotonic()
                try:
                    connect_kwargs: dict[str, Any] = {
                        "additional_headers": self._headers,
                        "max_size": MAX_MESSAGE,
                        "ping_interval": SOCKET_PING_SECONDS,
                        "ping_timeout": SOCKET_PING_SECONDS,
                        "close_timeout": 1,
                    }
                    if (ssl_ctx := _relay_ssl_context(self._address)) is not None:
                        connect_kwargs["ssl"] = ssl_ctx
                    async with _WithoutRedirects(self._address, **connect_kwargs) as socket:
                        await self._serve(socket)
                except websockets.exceptions.InvalidStatus as exc:
                    if exc.response.status_code == 403:
                        self.parked_reason = "room_auth_mismatch"
                        self._gen_event.set()
                    logger.warning("The relay refused this computer (HTTP %s)", exc.response.status_code)
                except (OSError, TimeoutError, websockets.exceptions.WebSocketException) as exc:
                    detail = getattr(exc, "errno", None) or getattr(exc, "reason", None)
                    if detail:
                        logger.warning("No connection to the relay: %s (%s)", type(exc).__name__, detail)
                    else:
                        logger.warning("No connection to the relay: %s", type(exc).__name__)
                if time.monotonic() - began > LONGEST_PAUSE:
                    pause = FIRST_PAUSE  # It worked for a while, so this is a new problem.
                if self.parked_reason is None:
                    try:
                        await asyncio.wait_for(self._wake.wait(), timeout=pause)
                        pause = FIRST_PAUSE
                    except TimeoutError:
                        pause = min(pause * 2, LONGEST_PAUSE)
                    finally:
                        self._wake.clear()
        finally:
            self._gen_event.set()

    async def _serve(self, socket: Any) -> None:
        self._socket = socket
        self.connected = True
        self._connect_gen += 1
        self._gen_event.set()
        self.on_socket_connected()
        helpers = [asyncio.create_task(self._write(socket)), asyncio.create_task(self._ping())]
        try:
            async for raw in socket:
                self._heard(raw)
        finally:
            self.connected = False
            self._has_room.set()
            self.all_left()
            self.on_socket_disconnected()
            for helper in helpers:
                helper.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
            self._outgoing.clear()
            self._waiting_bytes = 0
            if socket.close_code == HOST_REPLACED:
                self.parked_reason = "host_superseded"
                self._gen_event.set()
                logger.error("Another helper has taken this computer's place at the relay")

    def on_socket_connected(self) -> None:
        pass

    def on_socket_disconnected(self) -> None:
        pass


class _Peer:
    """The line to one phone in the room."""

    address = RELAY_HOST

    def __init__(self, relay: Relay, name: str) -> None:
        self._relay, self._name = relay, name

    def write(self, packet: bytes) -> None:
        self._relay.tell(self._name, base64.b64encode(packet).decode("ascii"))

    @property
    def unread(self) -> int:
        return 0  # Counted for all phones together, in `Room.tell`.

    async def room(self) -> None:
        await self._relay.room()

    def close(self, *, politely: bool = False) -> None:
        # The relay cannot be asked to close the line of a phone. Nothing at all says it.
        self._relay.phones.pop(self._name, None)
        self._relay._guest_peers.discard(self._name)
        self._relay.tell(self._name, "")


class Relay(Room):
    """The room in the pairing code. Everything in it goes through the channel."""

    def __init__(
        self,
        app: ASGIApp,
        devices: Devices,
        config: ServerConfig,
        url: str,
        *,
        on_hook: Callable[[str, str], Any] | None = None,
        hooks_provider: Callable[[], tuple[Sequence[str], bool]] | None = None,
    ) -> None:
        super().__init__(
            url,
            config.wormhole_room_id,
            config.wormhole_host_secret,
            config.wormhole_client_proof,
            host_pub=_host_pub_from_mac_key(config.mac_key),
        )
        self._app, self._devices, self._config = app, devices, config
        self.room_id = config.wormhole_room_id
        self.url = url.rstrip("/")
        self.phones: dict[str, Phone] = {}
        self._guest_peers: set[str] = set()
        self.apns_configured = False
        self.apns_probed = False
        self.on_hook = on_hook
        self.hooks_provider = hooks_provider
        self._probe_task: asyncio.Task[None] | None = None

    def on_socket_connected(self) -> None:
        if self._probe_task is not None and not self._probe_task.done():
            self._probe_task.cancel()
        self._probe_task = asyncio.get_running_loop().create_task(self._delayed_probe())
        if self.hooks_provider is not None:
            try:
                hook_ids, paused = self.hooks_provider()
                self.send_hooks(hook_ids, paused)
            except Exception as exc:
                logger.warning("Could not send wormhole_hooks on connect: %s", type(exc).__name__)

    def hook(self, delivery_id: str, box: str) -> None:
        if self.on_hook is None:
            return
        try:
            self.on_hook(delivery_id, box)
        except Exception as exc:
            logger.warning("Could not handle wormhole_hook: %s", type(exc).__name__)

    def on_socket_disconnected(self) -> None:
        if self._probe_task is not None and not self._probe_task.done():
            self._probe_task.cancel()
        self._probe_task = None

    async def stop(self) -> None:
        if self._probe_task is not None and not self._probe_task.done():
            self._probe_task.cancel()
            await asyncio.gather(self._probe_task, return_exceptions=True)
        self._probe_task = None
        await super().stop()

    async def _delayed_probe(self) -> None:
        await asyncio.sleep(HEALTH_PROBE_DELAY)
        if self.connected:
            await self.probe_health()

    async def probe_health(self) -> bool:
        """Query the relay's GET /health and cache whether APNs is configured."""
        _, health_url = resolve_push_url(self.url, self._config.wormhole_room_id)
        if not health_url:
            self.apns_configured = False
            self.apns_probed = True
            return False
        try:
            async with httpx.AsyncClient(timeout=HEALTH_PROBE_TIMEOUT, follow_redirects=False) as client:
                response = await client.get(health_url)
            if response.status_code == 200:
                data = response.json()
                self.apns_configured = bool(isinstance(data, dict) and data.get("apns_configured"))
            else:
                self.apns_configured = False
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.debug("Relay health probe failed: %s", type(exc).__name__)
            self.apns_configured = False
        self.apns_probed = True
        return self.apns_configured

    async def register_guest_proof(self, proof_hash: str, *, expires_at: int) -> str:
        """Register a SHA-256 guest proof hash on the relay room.

        Returns 'registered', 'unavailable', 'unsupported', or 'failed'.
        """
        if not _PROOF_HASH_RE.fullmatch(proof_hash):
            raise ValueError("Invalid guest proof hash")
        if isinstance(expires_at, bool) or not isinstance(expires_at, int) or expires_at <= 0:
            raise ValueError("Invalid guest expiry")
        endpoint = guest_proof_url(self.url, self.room_id)
        if not endpoint:
            return "unavailable"
        try:
            async with httpx.AsyncClient(timeout=HEALTH_PROBE_TIMEOUT, follow_redirects=False) as client:
                response = await client.post(
                    endpoint,
                    headers={"X-Wormhole-Host-Auth": self.host_auth},
                    json={"proof_hash": proof_hash, "expires_at": expires_at},
                )
            if response.status_code in (200, 201, 204):
                return "registered"
            if response.status_code in (404, 405, 501):
                logger.debug("Relay guest registration unsupported (HTTP %s)", response.status_code)
                return "unsupported"
            logger.warning("Relay refused guest proof registration (HTTP %s)", response.status_code)
            return "failed"
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.warning("Relay guest proof registration failed: %s", type(exc).__name__)
            return "failed"

    async def revoke_guest_proof(self, proof_hash: str) -> bool:
        """Delete a SHA-256 guest proof hash from the relay room without failing local revocation."""
        if not _PROOF_HASH_RE.fullmatch(proof_hash):
            raise ValueError("Invalid guest proof hash")
        endpoint = guest_proof_url(self.url, self.room_id, proof_hash)
        if not endpoint:
            return False
        try:
            async with httpx.AsyncClient(timeout=HEALTH_PROBE_TIMEOUT, follow_redirects=False) as client:
                response = await client.delete(
                    endpoint,
                    headers={"X-Wormhole-Host-Auth": self.host_auth},
                )
            if response.status_code in (200, 204):
                return True
            if response.status_code == 404:
                # Plain-text 404 means the relay lacks the guest route; JSON status confirms absence.
                try:
                    body = response.json()
                except ValueError:
                    logger.debug("Relay guest revocation unsupported (HTTP 404)")
                    return False
                if isinstance(body, dict) and body.get("status") in ("not_found", "room_not_ready"):
                    return True
                logger.debug("Relay guest revocation unsupported (HTTP 404)")
                return False
            if response.status_code in (405, 501):
                logger.debug("Relay guest revocation unsupported (HTTP %s)", response.status_code)
                return False
            logger.warning("Relay refused guest proof revocation (HTTP %s)", response.status_code)
            return False
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.warning("Relay guest proof revocation failed: %s", type(exc).__name__)
            return False

    def came_with_role(self, peer: str, text: str, role: str | None) -> None:
        self.came(peer, text, role=role)

    def came(self, peer: str, text: str, *, role: str | None = None) -> None:
        try:
            packet = base64.b64decode(text, validate=True)
        except ValueError:
            return  # Not a packet, so no phone sent it.
        phone = self.phones.get(peer)
        if phone is not None:
            if role is not None and (role == "guest") != (peer in self._guest_peers):
                return
            phone.receive(packet)
            return
        if role == "guest":
            guest_ids = [pid for pid in self.phones if pid in self._guest_peers]
            self._guest_peers.intersection_update(guest_ids)
            while len(guest_ids) >= MAX_TOTAL_GUEST_CONNECTIONS:
                waiting = [pid for pid in guest_ids if not self.phones[pid].is_known]
                if not waiting:
                    return
                evicted_id = waiting[0]
                guest_ids.remove(evicted_id)
                self._guest_peers.discard(evicted_id)
                self.phones[evicted_id].end()
            phone = Phone(self._app, self._devices, _Peer(self, peer), greeting=GREETING_SECONDS)
            self._guest_peers.add(peer)
            self.phones[peer] = phone
            phone.receive(packet)
            return
        # Keep known guests and relay-tagged guests out of the client cap so they cannot evict paired devices.
        non_guests = [
            p
            for pid, p in self.phones.items()
            if pid not in self._guest_peers and not p.device.startswith(GUEST_PREFIX)
        ]
        while len(non_guests) >= MAX_PEERS:
            waiting = [p for p in non_guests if not p.is_known]
            if not waiting:
                # Never evict a paired device for an unintroduced peer.
                return
            evicted = waiting[0]
            non_guests.remove(evicted)
            evicted.end()
        phone = Phone(self._app, self._devices, _Peer(self, peer), greeting=GREETING_SECONDS)
        self.phones[peer] = phone
        phone.receive(packet)

    def left(self, peer: str) -> None:
        self._guest_peers.discard(peer)
        if (phone := self.phones.get(peer)) is not None:
            phone.end()

    def all_left(self) -> None:
        self._guest_peers.clear()
        for phone in list(self.phones.values()):
            phone.end()
