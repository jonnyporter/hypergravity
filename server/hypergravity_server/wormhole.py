"""Hypergravity Wormhole v2 E2EE client bridge and cryptographic primitives.

Implements the zero-knowledge AES-256-GCM + HKDF-SHA256 v2 tunnel protocol
defined in WORMHOLE.md:
- Separate host/client relay authentication proofs (X-Wormhole-Host-Auth and
  X-Wormhole-Client-Auth).
- Per-peer authenticated v2 handshake (wormhole_hello / wormhole_welcome) with
  fresh 16-byte client/host nonces bound into per-session HKDF keys and AAD.
- Chunked large HTTP responses (256 KiB chunks, 32 MiB cap, bounded 413) with
  UTF-8 frame-size enforcement below the 16 MiB relay limit.
- Strict per-peer HTTP task tracking, per-channel ordered event queues,
  no-redirect WebSocket connect, and dead-socket ping/timeout detection.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import httpx
import websockets
import websockets.asyncio.client as ws_asyncio_client
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .clients import RELAY_HOST
from .config import normalize_wormhole_url
from .files.api import FILES_SOCKET, hear as hear_page

if TYPE_CHECKING:
    from fastapi import FastAPI
    from .agent import AgentRunner
    from .config import ServerConfig

logger = logging.getLogger("hypergravity.wormhole")

WORMHOLE_PROTOCOL_VERSION = 2
WORMHOLE_KEEPALIVE_INTERVAL_SECONDS = 25.0
WORMHOLE_WS_PING_INTERVAL_SECONDS = 20.0
WORMHOLE_WS_PING_TIMEOUT_SECONDS = 20.0
# The relay does not answer a close, so waiting for it only holds up quitting.
WORMHOLE_WS_CLOSE_TIMEOUT_SECONDS = 1.0
WORMHOLE_BACKOFF_INITIAL_SECONDS = 1.0
WORMHOLE_BACKOFF_MAX_SECONDS = 30.0
WORMHOLE_MAX_FRAME_BYTES = 16 * 1024 * 1024
WORMHOLE_SAFE_MAX_FRAME_BYTES = 15_500_000
WORMHOLE_HTTP_CHUNK_BYTES = 256 * 1024
WORMHOLE_MAX_HTTP_RESPONSE_BYTES = 32 * 1024 * 1024
WORMHOLE_MAX_INFLIGHT_HTTP_PER_PEER = 16
WORMHOLE_MAX_INFLIGHT_HTTP_TOTAL = 64
WORMHOLE_CHANNEL_QUEUE_MAXSIZE = 256

_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_ALLOWED_HTTP_METHODS = frozenset(
    {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
)
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "host",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-length",
    }
)

ClientEventDispatcher = Callable[..., Awaitable[None]]


class WormholeCryptoError(ValueError):
    """Raised when Wormhole key derivation, handshake, envelope validation, or decryption fails."""


class WormholeFrameTooLargeError(ValueError):
    """Raised when a serialized Wormhole frame exceeds the safe relay size limit."""


class _NoRedirectConnect(ws_asyncio_client.connect):
    """WebSocket connect subclass that refuses all HTTP redirects so room auth headers never leak."""

    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


def b64url_encode(data: bytes) -> str:
    """Encode bytes as URL-safe base64 without '=' padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(data: str) -> bytes:
    """Decode strict unpadded URL-safe base64 into bytes."""
    if not isinstance(data, str) or not data or not _B64URL_RE.match(data):
        raise WormholeCryptoError("Invalid base64url encoding")
    pad_len = (-len(data)) % 4
    try:
        return base64.urlsafe_b64decode(data + ("=" * pad_len))
    except Exception as exc:
        raise WormholeCryptoError("Failed to decode base64url") from exc


def _token_matches(provided: str | None, expected: str) -> bool:
    if (
        not isinstance(provided, str)
        or not provided
        or not isinstance(expected, str)
        or not expected
    ):
        return False
    if not provided.isascii() or not expected.isascii():
        return False
    return secrets.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def _decode_http_body_b64(body_b64: Any) -> bytes:
    if body_b64 in (None, ""):
        return b""
    if not isinstance(body_b64, str):
        raise ValueError("body_b64 must be a string")
    stripped = body_b64.strip()
    if not stripped:
        return b""
    pad_len = (-len(stripped)) % 4
    padded = stripped + ("=" * pad_len)
    if "-" in stripped or "_" in stripped:
        return base64.urlsafe_b64decode(padded)
    return base64.b64decode(padded, validate=True)


def _extract_bearer(authorization: Any) -> str | None:
    if not isinstance(authorization, str) or not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def build_wormhole_ws_url(base_url: str, room_id: str) -> str:
    """Convert a normalized Wormhole relay origin to the room WebSocket URL."""
    normalized = normalize_wormhole_url(base_url)
    if not normalized:
        raise ValueError("Wormhole relay URL is disabled or empty")
    if normalized.startswith("https://"):
        ws_base = "wss://" + normalized[len("https://") :]
    elif normalized.startswith("http://"):
        ws_base = "ws://" + normalized[len("http://") :]
    else:
        raise ValueError(f"Unexpected normalized Wormhole URL: {normalized!r}")
    return f"{ws_base}/v1/wormhole/{room_id}"


@dataclass(frozen=True)
class WormholeKeys:
    """HKDF-SHA256 derived Wormhole root authentication proofs and handshake key."""

    master_key: bytes
    client_proof_b64: str
    host_proof_b64: str
    handshake_key: bytes

    @property
    def auth_proof_b64(self) -> str:
        """Client relay proof sent in X-Wormhole-Auth (and host's X-Wormhole-Client-Auth)."""
        return self.client_proof_b64


def derive_wormhole_keys(
    master_key: bytes,
    room_id: str,
    *,
    host_secret: bytes | None = None,
) -> WormholeKeys:
    """Derive Wormhole v2 client proof, handshake key, and optional host proof via HKDF-SHA256."""
    if not isinstance(master_key, (bytes, bytearray)) or len(master_key) != 32:
        raise WormholeCryptoError("master_key must be exactly 32 bytes")
    if not isinstance(room_id, str) or not room_id:
        raise WormholeCryptoError("room_id must be a non-empty string")
    if host_secret is not None and (
        not isinstance(host_secret, (bytes, bytearray)) or len(host_secret) != 32
    ):
        raise WormholeCryptoError("host_secret must be exactly 32 bytes")

    ikm = bytes(master_key)

    def _derive(source: bytes, label: str) -> bytes:
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"",
            info=f"{label}:{room_id}".encode("utf-8"),
        )
        return hkdf.derive(source)

    client_proof = _derive(ikm, "hypergravity-wormhole-auth-v1")
    handshake_key = _derive(ikm, "hypergravity-wormhole-hs-v2")
    host_proof_b64 = (
        b64url_encode(_derive(bytes(host_secret), "hypergravity-wormhole-host-v1"))
        if host_secret is not None
        else ""
    )

    return WormholeKeys(
        master_key=ikm,
        client_proof_b64=b64url_encode(client_proof),
        host_proof_b64=host_proof_b64,
        handshake_key=handshake_key,
    )


def derive_wormhole_session_keys(
    master_key: bytes, room_id: str, cn: str, hn: str
) -> tuple[bytes, bytes]:
    """Derive per-peer v2 directional AES-256-GCM keys (m2i_key, i2m_key)."""
    cn_bytes = b64url_decode(cn)
    hn_bytes = b64url_decode(hn)
    if len(cn_bytes) != 16:
        raise WormholeCryptoError(f"Invalid client nonce length: {len(cn_bytes)}")
    if len(hn_bytes) != 16:
        raise WormholeCryptoError(f"Invalid host nonce length: {len(hn_bytes)}")
    salt = cn_bytes + hn_bytes
    m2i_key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=f"hypergravity-wormhole-m2i-v2:{room_id}".encode("utf-8"),
    ).derive(master_key)
    i2m_key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=f"hypergravity-wormhole-i2m-v2:{room_id}".encode("utf-8"),
    ).derive(master_key)
    return m2i_key, i2m_key


def compute_handshake_signature(
    handshake_key: bytes, room_id: str, cn: str, hn: str
) -> str:
    """Compute base64url-encoded HMAC-SHA256(handshake_key, f'v2:{room_id}:{cn}:{hn}')."""
    msg = f"v2:{room_id}:{cn}:{hn}".encode("utf-8")
    digest = hmac.new(handshake_key, msg, hashlib.sha256).digest()
    return b64url_encode(digest)


@dataclass
class _PeerSession:
    cn: str
    hn: str
    send_aes: AESGCM
    recv_aes: AESGCM
    send_seq: int = 0
    last_recv_seq: int = 0


class WormholeCipher:
    """Stateful per-peer v2 AES-256-GCM cipher with authenticated handshake and replay protection."""

    def __init__(
        self,
        keys: WormholeKeys,
        room_id: str,
        *,
        role: Literal["host", "client"] = "host",
    ) -> None:
        self.keys = keys
        self.room_id = room_id
        self.role = role
        if role == "host":
            self._send_dir = "m2i"
            self._recv_dir = "i2m"
        elif role == "client":
            self._send_dir = "i2m"
            self._recv_dir = "m2i"
        else:
            raise ValueError(f"Invalid Wormhole role: {role!r}")

        self._sessions: dict[str, _PeerSession] = {}
        self._pending_cn: dict[str, str] = {}

    def has_session(self, peer_id: str) -> bool:
        return peer_id in self._sessions

    def get_session_id(self, peer_id: str) -> tuple[str, str] | None:
        session = self._sessions.get(peer_id)
        if session is None:
            return None
        return (session.cn, session.hn)

    def create_hello(self, peer_id: str = "default") -> str:
        """Client-side: generate a fresh 16-byte client nonce and return wormhole_hello JSON."""
        if self.role != "client":
            raise WormholeCryptoError("Only clients can initiate wormhole_hello")
        cn = b64url_encode(os.urandom(16))
        self._pending_cn[peer_id] = cn
        self._sessions.pop(peer_id, None)
        return json.dumps(
            {"v": WORMHOLE_PROTOCOL_VERSION, "type": "wormhole_hello", "cn": cn},
            separators=(",", ":"),
        )

    def process_hello(self, hello_json: str, peer_id: str = "default") -> str:
        """Host-side: validate wormhole_hello, install fresh peer session, and return wormhole_welcome JSON."""
        if self.role != "host":
            raise WormholeCryptoError("Only hosts can process wormhole_hello")
        if not isinstance(hello_json, str):
            raise WormholeCryptoError("Handshake hello must be a JSON string")
        try:
            obj = json.loads(hello_json)
        except (json.JSONDecodeError, ValueError, RecursionError) as exc:
            raise WormholeCryptoError("Malformed wormhole_hello JSON") from exc
        if not isinstance(obj, dict):
            raise WormholeCryptoError("wormhole_hello must be a JSON object")

        version = obj.get("v")
        if type(version) is not int or version != WORMHOLE_PROTOCOL_VERSION:
            raise WormholeCryptoError(f"Unsupported handshake version: {version!r}")
        if obj.get("type") != "wormhole_hello":
            raise WormholeCryptoError("Expected wormhole_hello message type")

        cn = obj.get("cn")
        if not isinstance(cn, str):
            raise WormholeCryptoError("Missing client nonce")
        cn_bytes = b64url_decode(cn)
        if len(cn_bytes) != 16:
            raise WormholeCryptoError(f"Invalid client nonce length: {len(cn_bytes)}")

        hn = b64url_encode(os.urandom(16))
        sig = compute_handshake_signature(self.keys.handshake_key, self.room_id, cn, hn)
        m2i_key, i2m_key = derive_wormhole_session_keys(
            self.keys.master_key, self.room_id, cn, hn
        )

        self._sessions[peer_id] = _PeerSession(
            cn=cn,
            hn=hn,
            send_aes=AESGCM(m2i_key),
            recv_aes=AESGCM(i2m_key),
            send_seq=0,
            last_recv_seq=0,
        )

        return json.dumps(
            {
                "v": WORMHOLE_PROTOCOL_VERSION,
                "type": "wormhole_welcome",
                "cn": cn,
                "hn": hn,
                "sig": sig,
            },
            separators=(",", ":"),
        )

    def process_welcome(self, welcome_json: str, peer_id: str = "default") -> None:
        """Client-side: verify host's wormhole_welcome signature and activate peer session keys."""
        if self.role != "client":
            raise WormholeCryptoError("Only clients can process wormhole_welcome")
        expected_cn = self._pending_cn.get(peer_id)
        if not expected_cn:
            raise WormholeCryptoError("No pending wormhole_hello for peer")
        if not isinstance(welcome_json, str):
            raise WormholeCryptoError("Handshake welcome must be a JSON string")
        try:
            obj = json.loads(welcome_json)
        except (json.JSONDecodeError, ValueError, RecursionError) as exc:
            raise WormholeCryptoError("Malformed wormhole_welcome JSON") from exc
        if not isinstance(obj, dict):
            raise WormholeCryptoError("wormhole_welcome must be a JSON object")

        version = obj.get("v")
        if type(version) is not int or version != WORMHOLE_PROTOCOL_VERSION:
            raise WormholeCryptoError(f"Unsupported handshake version: {version!r}")
        if obj.get("type") != "wormhole_welcome":
            raise WormholeCryptoError("Expected wormhole_welcome message type")

        cn = obj.get("cn")
        hn = obj.get("hn")
        sig = obj.get("sig")
        if not isinstance(cn, str) or not isinstance(hn, str) or not isinstance(sig, str):
            raise WormholeCryptoError("Missing handshake welcome fields")
        if not _token_matches(cn, expected_cn):
            raise WormholeCryptoError("Client nonce mismatch in wormhole_welcome")

        hn_bytes = b64url_decode(hn)
        if len(hn_bytes) != 16:
            raise WormholeCryptoError(f"Invalid host nonce length: {len(hn_bytes)}")

        expected_sig = compute_handshake_signature(
            self.keys.handshake_key, self.room_id, cn, hn
        )
        if not _token_matches(sig, expected_sig):
            raise WormholeCryptoError("Invalid wormhole_welcome signature")

        m2i_key, i2m_key = derive_wormhole_session_keys(
            self.keys.master_key, self.room_id, cn, hn
        )
        self._sessions[peer_id] = _PeerSession(
            cn=cn,
            hn=hn,
            send_aes=AESGCM(i2m_key),
            recv_aes=AESGCM(m2i_key),
            send_seq=0,
            last_recv_seq=0,
        )
        self._pending_cn.pop(peer_id, None)

    def encrypt_message(self, payload: dict[str, Any], peer_id: str = "default") -> str:
        """Encrypt a JSON payload into an E2EE Wormhole v2 envelope string."""
        session = self._sessions.get(peer_id)
        if session is None:
            raise WormholeCryptoError("Peer has not completed v2 handshake")

        seq = session.send_seq + 1
        nonce = os.urandom(12)
        aad = f"{self.room_id}:{self._send_dir}:{session.cn}:{session.hn}:{seq}".encode(
            "utf-8"
        )
        plaintext = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        ciphertext = session.send_aes.encrypt(nonce, plaintext, aad)

        envelope = {
            "v": WORMHOLE_PROTOCOL_VERSION,
            "s": seq,
            "n": b64url_encode(nonce),
            "c": b64url_encode(ciphertext),
        }
        encoded = json.dumps(envelope, separators=(",", ":"))
        session.send_seq = seq
        return encoded

    def rollback_last_send_seq(self, peer_id: str) -> None:
        """Roll back the most recently allocated send sequence number (used if framing aborts before send)."""
        session = self._sessions.get(peer_id)
        if session is not None and session.send_seq > 0:
            session.send_seq -= 1

    def decrypt_message(self, envelope_json: str, peer_id: str = "default") -> dict[str, Any]:
        """Validate handshake state, replay-check, and decrypt an E2EE Wormhole v2 envelope string."""
        session = self._sessions.get(peer_id)
        if session is None:
            raise WormholeCryptoError("Peer has not completed v2 handshake")

        if not isinstance(envelope_json, str):
            raise WormholeCryptoError("Envelope must be a JSON string")
        try:
            env = json.loads(envelope_json)
        except (json.JSONDecodeError, ValueError, RecursionError) as exc:
            raise WormholeCryptoError("Malformed envelope JSON") from exc
        if not isinstance(env, dict):
            raise WormholeCryptoError("Envelope must be a JSON object")

        version = env.get("v")
        if type(version) is not int or version != WORMHOLE_PROTOCOL_VERSION:
            raise WormholeCryptoError(f"Unsupported envelope version: {version!r}")

        seq = env.get("s")
        if type(seq) is not int or seq <= 0:
            raise WormholeCryptoError(f"Invalid sequence number: {seq!r}")

        if seq <= session.last_recv_seq:
            raise WormholeCryptoError(
                f"Replay or out-of-order sequence: {seq} <= {session.last_recv_seq}"
            )

        nonce_b64 = env.get("n")
        ciphertext_b64 = env.get("c")
        if not isinstance(nonce_b64, str) or not isinstance(ciphertext_b64, str):
            raise WormholeCryptoError("Missing nonce or ciphertext")

        nonce = b64url_decode(nonce_b64)
        if len(nonce) != 12:
            raise WormholeCryptoError(f"Invalid nonce length: {len(nonce)}")

        ciphertext = b64url_decode(ciphertext_b64)
        if len(ciphertext) < 16:
            raise WormholeCryptoError("Ciphertext too short to include GCM tag")

        aad = f"{self.room_id}:{self._recv_dir}:{session.cn}:{session.hn}:{seq}".encode(
            "utf-8"
        )
        try:
            plaintext = session.recv_aes.decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise WormholeCryptoError("GCM authentication failed") from exc

        try:
            decoded = json.loads(plaintext.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
            raise WormholeCryptoError("Decrypted payload is not valid JSON") from exc
        if not isinstance(decoded, dict):
            raise WormholeCryptoError("Decrypted payload must be a JSON object")

        # Advance sequence floor only after full authentication and parsing succeed.
        session.last_recv_seq = seq
        return decoded

    def reset_peer(self, peer_id: str) -> None:
        """Clear session keys and sequence counters for a disconnected peer."""
        self._sessions.pop(peer_id, None)
        self._pending_cn.pop(peer_id, None)

    def reset_all(self) -> None:
        """Clear all per-peer session keys and counters after a relay reconnect."""
        self._sessions.clear()
        self._pending_cn.clear()


class _WormholeVirtualSocket:
    """WebSocket-compatible SessionBroadcaster subscriber backed by an isolated Wormhole channel."""

    def __init__(
        self,
        *,
        bridge: WormholeHostBridge,
        conn_gen: int,
        ws: Any,
        peer_id: str,
        peer_session_id: tuple[str, str] | None,
        channel_id: str,
        session_id: str,
    ) -> None:
        self._bridge = bridge
        self.conn_gen = conn_gen
        self.ws = ws
        self.peer_id = peer_id
        self.peer_session_id = peer_session_id
        self.channel_id = channel_id
        self.session_id = session_id
        # Set when it is for open files and not for a session.
        self.page: str | None = None
        self._closed = False
        self.event_queue: asyncio.Queue[Any] = asyncio.Queue(
            maxsize=WORMHOLE_CHANNEL_QUEUE_MAXSIZE
        )
        self.worker_task: asyncio.Task[None] | None = None

    async def send_json(self, payload: dict[str, Any]) -> None:
        if self._closed:
            raise ConnectionError("Wormhole virtual channel is closed")
        await self._bridge.send_encrypted(
            self.peer_id,
            {
                "kind": "ws_event",
                "channel_id": self.channel_id,
                "payload": payload,
            },
            expected_gen=self.conn_gen,
            expected_ws=self.ws,
            expected_session=self.peer_session_id,
        )

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self._closed:
            return
        self._closed = True
        self._bridge._unregister_channel_local(self.peer_id, self.channel_id)
        try:
            await self._bridge.send_encrypted(
                self.peer_id,
                {
                    "kind": "ws_closed",
                    "channel_id": self.channel_id,
                    "code": code,
                    "reason": reason or "Closed",
                },
                expected_gen=self.conn_gen,
                expected_ws=self.ws,
                expected_session=self.peer_session_id,
            )
        except Exception:
            pass


class WormholeHostBridge:
    """Maintains an outbound E2EE v2 WebSocket bridge to the Hypergravity Wormhole relay."""

    def __init__(
        self,
        *,
        app: FastAPI,
        config: ServerConfig,
        dispatch_client_event: ClientEventDispatcher,
        wormhole_url: str | None = None,
        keepalive_interval: float = WORMHOLE_KEEPALIVE_INTERVAL_SECONDS,
        ws_ping_interval: float = WORMHOLE_WS_PING_INTERVAL_SECONDS,
        ws_ping_timeout: float = WORMHOLE_WS_PING_TIMEOUT_SECONDS,
        backoff_initial: float = WORMHOLE_BACKOFF_INITIAL_SECONDS,
        backoff_max: float = WORMHOLE_BACKOFF_MAX_SECONDS,
    ) -> None:
        effective_url = wormhole_url if wormhole_url is not None else config.wormhole_url
        if not effective_url:
            raise ValueError("Cannot initialize WormholeHostBridge without wormhole_url")

        self.app = app
        self.config = config
        self._dispatch_client_event = dispatch_client_event
        self.keepalive_interval = keepalive_interval
        self.ws_ping_interval = ws_ping_interval
        self.ws_ping_timeout = ws_ping_timeout
        self.backoff_initial = backoff_initial
        self.backoff_max = backoff_max

        master_key = b64url_decode(config.wormhole_key_b64)
        host_secret = b64url_decode(config.wormhole_host_secret)
        self.keys = derive_wormhole_keys(
            master_key,
            config.wormhole_room_id,
            host_secret=host_secret,
        )
        self.cipher = WormholeCipher(self.keys, config.wormhole_room_id, role="host")
        self.ws_url = build_wormhole_ws_url(effective_url, config.wormhole_room_id)

        self._ws: Any = None
        self._conn_gen: int = 0
        self._connected = False
        self._stopped = False
        self._parked_reason: str | None = None
        self._stop_event = asyncio.Event()
        self._send_lock = asyncio.Lock()
        self._run_task: asyncio.Task[None] | None = None
        self._http_tasks: dict[tuple[int, str], set[asyncio.Task[Any]]] = {}
        self._total_http_tasks: int = 0
        self._asgi_client: httpx.AsyncClient | None = None

        # Active virtual session channels keyed by (peer_id, channel_id).
        self._channels: dict[tuple[str, str], _WormholeVirtualSocket] = {}
        self._peer_channels: dict[str, set[str]] = {}

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def parked_reason(self) -> str | None:
        return self._parked_reason

    def start(self) -> None:
        """Start the background Wormhole relay connection loop."""
        if self._run_task is not None and not self._run_task.done():
            return
        self._stopped = False
        self._parked_reason = None
        self._stop_event.clear()
        self._run_task = asyncio.create_task(
            self._run_loop(), name="hg-wormhole-host-bridge"
        )

    async def stop(self) -> None:
        """Stop the Wormhole bridge, close active sockets, cancel peer tasks, and clean up channels."""
        self._stopped = True
        self._stop_event.set()

        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

        if self._run_task is not None:
            self._run_task.cancel()
            try:
                await self._run_task
            except asyncio.CancelledError:
                pass
            self._run_task = None

        await self._cleanup_all_peers_async()
        self._connected = False
        self._ws = None

        if self._asgi_client is not None:
            await self._asgi_client.aclose()
            self._asgi_client = None

    def _get_asgi_client(self) -> httpx.AsyncClient:
        if self._asgi_client is None:
            self._asgi_client = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app, client=(RELAY_HOST, 0)),
                base_url="http://wormhole.local",
            )
        return self._asgi_client

    async def _send_raw(
        self,
        text: str,
        *,
        expected_gen: int | None = None,
        expected_ws: Any = None,
    ) -> None:
        if len(text.encode("utf-8")) > WORMHOLE_SAFE_MAX_FRAME_BYTES:
            raise WormholeFrameTooLargeError("Serialized Wormhole frame exceeds safe limit")
        async with self._send_lock:
            ws = self._ws
            if ws is None:
                raise ConnectionError("Wormhole relay is not connected")
            if expected_gen is not None and expected_gen != self._conn_gen:
                raise ConnectionError("Stale Wormhole connection generation")
            if expected_ws is not None and ws is not expected_ws:
                raise ConnectionError("Stale Wormhole socket")
            await ws.send(text)

    async def send_encrypted(
        self,
        peer_id: str,
        payload: dict[str, Any],
        *,
        expected_gen: int | None = None,
        expected_ws: Any = None,
        expected_session: tuple[str, str] | None = None,
    ) -> None:
        """Encrypt and send a payload to a target peer in strict sequence order."""
        async with self._send_lock:
            ws = self._ws
            if ws is None:
                raise ConnectionError("Wormhole relay is not connected")
            if expected_gen is not None and expected_gen != self._conn_gen:
                raise ConnectionError("Stale Wormhole connection generation")
            if expected_ws is not None and ws is not expected_ws:
                raise ConnectionError("Stale Wormhole socket")
            if (
                expected_session is not None
                and self.cipher.get_session_id(peer_id) != expected_session
            ):
                raise ConnectionError("Stale Wormhole peer session")

            envelope = self.cipher.encrypt_message(payload, peer_id=peer_id)
            frame = json.dumps(
                {
                    "type": "wormhole_frame",
                    "peer_id": peer_id,
                    "envelope": envelope,
                },
                separators=(",", ":"),
            )
            if len(frame.encode("utf-8")) > WORMHOLE_SAFE_MAX_FRAME_BYTES:
                self.cipher.rollback_last_send_seq(peer_id)
                raise WormholeFrameTooLargeError(
                    "Encrypted Wormhole frame exceeds safe limit"
                )
            await ws.send(frame)

    async def _keepalive_loop(self, conn_gen: int, ws: Any) -> None:
        try:
            while not self._stopped and self._ws is ws and self._conn_gen == conn_gen:
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self.keepalive_interval
                    )
                    return
                except asyncio.TimeoutError:
                    pass
                if self._ws is not ws or self._conn_gen != conn_gen or self._stopped:
                    return
                await self._send_raw(
                    '{"type":"wormhole_ping"}',
                    expected_gen=conn_gen,
                    expected_ws=ws,
                )
        except asyncio.CancelledError:
            return
        except Exception:
            try:
                await ws.close()
            except Exception:
                pass

    async def _run_loop(self) -> None:
        backoff = self.backoff_initial
        headers = {
            "X-Wormhole-Role": "host",
            "X-Wormhole-Host-Auth": self.keys.host_proof_b64,
            "X-Wormhole-Client-Auth": self.keys.client_proof_b64,
        }

        while not self._stopped:
            keepalive_task: asyncio.Task[None] | None = None
            park_reason: str | None = None
            try:
                async with _NoRedirectConnect(
                    self.ws_url,
                    additional_headers=headers,
                    max_size=WORMHOLE_MAX_FRAME_BYTES,
                    ping_interval=self.ws_ping_interval,
                    ping_timeout=self.ws_ping_timeout,
                    close_timeout=WORMHOLE_WS_CLOSE_TIMEOUT_SECONDS,
                ) as ws:
                    self._conn_gen += 1
                    conn_gen = self._conn_gen
                    self._ws = ws
                    self._connected = True
                    backoff = self.backoff_initial
                    keepalive_task = asyncio.create_task(
                        self._keepalive_loop(conn_gen, ws),
                        name="hg-wormhole-keepalive",
                    )
                    async for raw in ws:
                        if isinstance(raw, bytes):
                            try:
                                raw = raw.decode("utf-8")
                            except UnicodeDecodeError:
                                continue
                        if not isinstance(raw, str):
                            continue
                        await self._handle_relay_message(conn_gen, ws, raw)

                    if getattr(ws, "close_code", None) == 4009:
                        park_reason = "host_superseded"
            except asyncio.CancelledError:
                break
            except websockets.exceptions.InvalidStatus as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                if status_code == 403:
                    park_reason = "room_auth_mismatch"
                    logger.error(
                        "Wormhole relay rejected host credentials with HTTP 403; "
                        "parking Wormhole bridge until room credentials are rotated or daemon restarts."
                    )
                elif not self._stopped:
                    logger.warning("Wormhole handshake rejected (HTTP %s): %s", status_code, exc)
            except websockets.exceptions.ConnectionClosed as exc:
                rcvd_code = getattr(getattr(exc, "rcvd", None), "code", None)
                if rcvd_code == 4009:
                    park_reason = "host_superseded"
                    logger.error(
                        "Wormhole host superseded by another daemon (close code 4009); "
                        "parking Wormhole bridge to prevent mutual eviction loop."
                    )
                elif not self._stopped:
                    logger.warning("Wormhole connection closed: %s", exc)
            except Exception as exc:
                if not self._stopped:
                    logger.warning("Wormhole connection error: %s", exc)
            finally:
                if keepalive_task is not None:
                    keepalive_task.cancel()
                    try:
                        await keepalive_task
                    except asyncio.CancelledError:
                        pass
                self._connected = False
                self._ws = None
                self._conn_gen += 1
                self._cleanup_all_peers()

            if park_reason is not None:
                self._parked_reason = park_reason
                break

            if self._stopped:
                break

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                break
            except asyncio.TimeoutError:
                backoff = min(backoff * 2.0, self.backoff_max)

    async def _handle_relay_message(self, conn_gen: int, ws: Any, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except (json.JSONDecodeError, ValueError, RecursionError):
            return
        if not isinstance(msg, dict):
            return

        msg_type = msg.get("type")
        if msg_type == "wormhole_pong":
            return

        if msg_type == "wormhole_peer":
            role = msg.get("role")
            online = msg.get("online")
            peer_id = msg.get("peer_id")
            if role == "client" and online is False and isinstance(peer_id, str) and peer_id:
                self._cleanup_peer(peer_id)
            return

        if msg_type != "wormhole_frame":
            return

        peer_id = msg.get("peer_id")
        envelope = msg.get("envelope")
        if not isinstance(peer_id, str) or not peer_id or not isinstance(envelope, str):
            return

        # Check for v2 handshake hello before attempting data decryption.
        try:
            peek = json.loads(envelope)
        except (json.JSONDecodeError, ValueError, RecursionError):
            return
        if not isinstance(peek, dict):
            return

        if peek.get("type") == "wormhole_hello":
            await self._handle_wormhole_hello(conn_gen, ws, peer_id, envelope)
            return

        try:
            inner = self.cipher.decrypt_message(envelope, peer_id=peer_id)
        except WormholeCryptoError as exc:
            logger.warning("Rejected Wormhole frame from peer %s: %s", peer_id, exc)
            return

        kind = inner.get("kind")
        if kind == "http_req":
            self._dispatch_http_req(conn_gen, ws, peer_id, inner)
        elif kind == "ws_open":
            await self._handle_ws_open(conn_gen, ws, peer_id, inner)
        elif kind == "ws_send":
            await self._handle_ws_send(conn_gen, ws, peer_id, inner)
        elif kind == "ws_close":
            self._handle_ws_close(peer_id, inner)

    async def _handle_wormhole_hello(
        self, conn_gen: int, ws: Any, peer_id: str, hello_json: str
    ) -> None:
        try:
            welcome_json = self.cipher.process_hello(hello_json, peer_id=peer_id)
        except WormholeCryptoError as exc:
            logger.warning("Rejected Wormhole v2 hello from peer %s: %s", peer_id, exc)
            return

        # Clean up any prior channels/HTTP tasks belonging to this peer_id without wiping the new session.
        self._cleanup_peer(peer_id, reset_cipher=False)

        routed = json.dumps(
            {
                "type": "wormhole_frame",
                "peer_id": peer_id,
                "envelope": welcome_json,
            },
            separators=(",", ":"),
        )
        try:
            await self._send_raw(routed, expected_gen=conn_gen, expected_ws=ws)
        except Exception as exc:
            logger.warning("Failed sending wormhole_welcome to peer %s: %s", peer_id, exc)
            self.cipher.reset_peer(peer_id)

    def _dispatch_http_req(
        self, conn_gen: int, ws: Any, peer_id: str, req: dict[str, Any]
    ) -> None:
        key = (conn_gen, peer_id)
        peer_tasks = self._http_tasks.get(key)
        peer_count = len(peer_tasks) if peer_tasks is not None else 0
        if (
            peer_count >= WORMHOLE_MAX_INFLIGHT_HTTP_PER_PEER
            or self._total_http_tasks >= WORMHOLE_MAX_INFLIGHT_HTTP_TOTAL
        ):
            req_id = str(req.get("req_id") or "")
            task = asyncio.create_task(
                self._send_http_error(
                    peer_id,
                    req_id,
                    429,
                    "Too many concurrent Wormhole HTTP requests",
                    expected_gen=conn_gen,
                    expected_ws=ws,
                )
            )
            self._track_http_task(conn_gen, peer_id, task)
            return

        task = asyncio.create_task(self._handle_http_req(conn_gen, ws, peer_id, req))
        self._track_http_task(conn_gen, peer_id, task)

    def _track_http_task(
        self, conn_gen: int, peer_id: str, task: asyncio.Task[Any]
    ) -> None:
        key = (conn_gen, peer_id)
        bucket = self._http_tasks.setdefault(key, set())
        bucket.add(task)
        self._total_http_tasks += 1

        def _on_done(done_task: asyncio.Task[Any]) -> None:
            existing = self._http_tasks.get(key)
            if existing is not None and done_task in existing:
                existing.discard(done_task)
                self._total_http_tasks = max(0, self._total_http_tasks - 1)
                if not existing:
                    self._http_tasks.pop(key, None)

        task.add_done_callback(_on_done)

    async def _handle_http_req(
        self, conn_gen: int, ws: Any, peer_id: str, req: dict[str, Any]
    ) -> None:
        peer_session_id = self.cipher.get_session_id(peer_id)
        req_id = str(req.get("req_id") or "")
        method = str(req.get("method") or "GET").upper()
        path = req.get("path")

        if method not in _ALLOWED_HTTP_METHODS:
            await self._send_http_error(
                peer_id,
                req_id,
                405,
                f"Unsupported method: {method}",
                expected_gen=conn_gen,
                expected_ws=ws,
                expected_session=peer_session_id,
            )
            return

        if (
            not isinstance(path, str)
            or not path.startswith("/")
            or path.startswith("//")
            or "\r" in path
            or "\n" in path
        ):
            await self._send_http_error(
                peer_id,
                req_id,
                400,
                "Invalid request path",
                expected_gen=conn_gen,
                expected_ws=ws,
                expected_session=peer_session_id,
            )
            return

        raw_headers = req.get("headers")
        headers: dict[str, str] = {}
        if isinstance(raw_headers, dict):
            for k, v in raw_headers.items():
                if not isinstance(k, str) or not isinstance(v, str):
                    continue
                if k.lower() in _HOP_BY_HOP_HEADERS:
                    continue
                if not k.isascii() or not v.isascii():
                    err_status = 401 if k.lower() == "authorization" else 400
                    err_msg = "Unauthorized" if err_status == 401 else "Invalid non-ASCII header"
                    await self._send_http_error(
                        peer_id,
                        req_id,
                        err_status,
                        err_msg,
                        expected_gen=conn_gen,
                        expected_ws=ws,
                        expected_session=peer_session_id,
                    )
                    return
                headers[k] = v

        try:
            body_bytes = _decode_http_body_b64(req.get("body_b64"))
        except Exception:
            await self._send_http_error(
                peer_id,
                req_id,
                400,
                "Invalid base64 request body",
                expected_gen=conn_gen,
                expected_ws=ws,
                expected_session=peer_session_id,
            )
            return

        try:
            client = self._get_asgi_client()
            resp = await client.request(
                method=method,
                url=path,
                headers=headers,
                content=body_bytes,
            )
            content = resp.content or b""
            content_type = resp.headers.get("content-type", "application/octet-stream")

            if len(content) > WORMHOLE_MAX_HTTP_RESPONSE_BYTES:
                await self._send_http_error(
                    peer_id,
                    req_id,
                    413,
                    "Response body exceeds Wormhole 32 MiB limit",
                    expected_gen=conn_gen,
                    expected_ws=ws,
                    expected_session=peer_session_id,
                )
                return

            if len(content) <= WORMHOLE_HTTP_CHUNK_BYTES:
                body_b64 = base64.b64encode(content).decode("ascii") if content else ""
                await self.send_encrypted(
                    peer_id,
                    {
                        "kind": "http_resp",
                        "req_id": req_id,
                        "status": resp.status_code,
                        "content_type": content_type,
                        "body_b64": body_b64,
                    },
                    expected_gen=conn_gen,
                    expected_ws=ws,
                    expected_session=peer_session_id,
                )
            else:
                total_chunks = math.ceil(len(content) / WORMHOLE_HTTP_CHUNK_BYTES)
                for idx in range(total_chunks):
                    if conn_gen != self._conn_gen or self._ws is not ws:
                        return
                    start = idx * WORMHOLE_HTTP_CHUNK_BYTES
                    chunk = content[start : start + WORMHOLE_HTTP_CHUNK_BYTES]
                    await self.send_encrypted(
                        peer_id,
                        {
                            "kind": "http_resp_chunk",
                            "req_id": req_id,
                            "status": resp.status_code,
                            "content_type": content_type,
                            "idx": idx,
                            "total": total_chunks,
                            "body_b64": base64.b64encode(chunk).decode("ascii"),
                        },
                        expected_gen=conn_gen,
                        expected_ws=ws,
                        expected_session=peer_session_id,
                    )
                    # Yield between chunks so live chat/approvals can acquire _send_lock promptly.
                    await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except WormholeFrameTooLargeError:
            await self._send_http_error(
                peer_id,
                req_id,
                413,
                "Encrypted response frame exceeds Wormhole frame cap",
                expected_gen=conn_gen,
                expected_ws=ws,
                expected_session=peer_session_id,
            )
        except ConnectionError:
            return
        except Exception as exc:
            logger.warning("Wormhole HTTP dispatch failed for %s %s: %s", method, path, exc)
            await self._send_http_error(
                peer_id,
                req_id,
                500,
                "Internal server error",
                expected_gen=conn_gen,
                expected_ws=ws,
                expected_session=peer_session_id,
            )

    async def _send_http_error(
        self,
        peer_id: str,
        req_id: str,
        status: int,
        detail: str,
        *,
        expected_gen: int | None = None,
        expected_ws: Any = None,
        expected_session: tuple[str, str] | None = None,
    ) -> None:
        payload = json.dumps({"detail": detail}).encode("utf-8")
        try:
            await self.send_encrypted(
                peer_id,
                {
                    "kind": "http_resp",
                    "req_id": req_id,
                    "status": status,
                    "content_type": "application/json",
                    "body_b64": base64.b64encode(payload).decode("ascii"),
                },
                expected_gen=expected_gen,
                expected_ws=expected_ws,
                expected_session=expected_session,
            )
        except Exception:
            pass

    async def _handle_ws_open(
        self, conn_gen: int, ws: Any, peer_id: str, msg: dict[str, Any]
    ) -> None:
        channel_id = str(msg.get("channel_id") or "").strip()
        session_id = str(msg.get("session_id") or "").strip()
        # The files that a page has open, which can be in several sessions.
        is_for_files = msg.get("path") == FILES_SOCKET
        if not channel_id:
            return

        try:
            token = _extract_bearer(msg.get("auth"))
            if not _token_matches(token, self.config.token):
                await self._send_ws_closed(
                    peer_id,
                    channel_id,
                    4401,
                    "Unauthorized",
                    expected_gen=conn_gen,
                    expected_ws=ws,
                )
                return

            db = self.app.state.db
            if not is_for_files and await db.get_session(session_id) is None:
                await self._send_ws_closed(
                    peer_id,
                    channel_id,
                    4404,
                    "Session not found",
                    expected_gen=conn_gen,
                    expected_ws=ws,
                )
                return

            # Clean up any prior channel using the same (peer_id, channel_id).
            self._close_channel_local(peer_id, channel_id)

            peer_session_id = self.cipher.get_session_id(peer_id)
            vsock = _WormholeVirtualSocket(
                bridge=self,
                conn_gen=conn_gen,
                ws=ws,
                peer_id=peer_id,
                peer_session_id=peer_session_id,
                channel_id=channel_id,
                session_id=session_id,
            )
            self._channels[(peer_id, channel_id)] = vsock
            self._peer_channels.setdefault(peer_id, set()).add(channel_id)
            if is_for_files:
                vsock.page = self.app.state.files.connect(vsock)
            else:
                self.app.state.broadcaster.connect(session_id, vsock)
            vsock.worker_task = asyncio.create_task(
                self._channel_worker(vsock),
                name=f"hg-wormhole-chan-{channel_id[:8]}",
            )

            try:
                await self.send_encrypted(
                    peer_id,
                    {
                        "kind": "ws_opened",
                        "channel_id": channel_id,
                        "session_id": session_id,
                    },
                    expected_gen=conn_gen,
                    expected_ws=ws,
                )
            except Exception:
                self._close_channel_local(peer_id, channel_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Wormhole ws_open failed for channel %s: %s", channel_id, exc)
            self._close_channel_local(peer_id, channel_id)
            await self._send_ws_closed(
                peer_id,
                channel_id,
                1011,
                "Channel open failed",
                expected_gen=conn_gen,
                expected_ws=ws,
            )

    async def _channel_worker(self, vsock: _WormholeVirtualSocket) -> None:
        """Process all client events for a single virtual channel in FIFO order, isolated from other peers."""
        agent: AgentRunner = self.app.state.agent
        try:
            while not vsock._closed:
                payload = await vsock.event_queue.get()
                if vsock._closed:
                    break
                try:
                    if vsock.page is not None:
                        await hear_page(self.app.state, vsock.page, RELAY_HOST, payload)
                        continue
                    await self._dispatch_client_event(
                        session_id=vsock.session_id,
                        payload=payload,
                        agent=agent,
                        send_json=vsock.send_json,
                    )
                except asyncio.CancelledError:
                    raise
                except (ValueError, RecursionError, Exception) as exc:
                    logger.warning(
                        "Wormhole channel %s event dispatch error: %s",
                        vsock.channel_id,
                        exc,
                    )
                    await vsock.close(1011, "Channel event error")
                    return
        except asyncio.CancelledError:
            return

    async def _handle_ws_send(
        self, conn_gen: int, ws: Any, peer_id: str, msg: dict[str, Any]
    ) -> None:
        channel_id = str(msg.get("channel_id") or "").strip()
        vsock = self._channels.get((peer_id, channel_id))
        if vsock is None or vsock._closed:
            if channel_id:
                await self._send_ws_closed(
                    peer_id,
                    channel_id,
                    1012,
                    "Channel not open",
                    expected_gen=conn_gen,
                    expected_ws=ws,
                )
            return

        payload = msg.get("payload")
        try:
            vsock.event_queue.put_nowait(payload)
        except asyncio.QueueFull:
            logger.warning("Wormhole channel %s queue overloaded; closing channel", channel_id)
            await vsock.close(1013, "Channel queue overloaded")

    def _handle_ws_close(self, peer_id: str, msg: dict[str, Any]) -> None:
        channel_id = str(msg.get("channel_id") or "").strip()
        if channel_id:
            self._close_channel_local(peer_id, channel_id)

    async def _send_ws_closed(
        self,
        peer_id: str,
        channel_id: str,
        code: int,
        reason: str,
        *,
        expected_gen: int | None = None,
        expected_ws: Any = None,
    ) -> None:
        try:
            await self.send_encrypted(
                peer_id,
                {
                    "kind": "ws_closed",
                    "channel_id": channel_id,
                    "code": code,
                    "reason": reason,
                },
                expected_gen=expected_gen,
                expected_ws=expected_ws,
            )
        except Exception:
            pass

    def _unregister_channel_local(self, peer_id: str, channel_id: str) -> None:
        vsock = self._channels.pop((peer_id, channel_id), None)
        chans = self._peer_channels.get(peer_id)
        if chans is not None:
            chans.discard(channel_id)
            if not chans:
                self._peer_channels.pop(peer_id, None)
        if vsock is not None:
            vsock._closed = True
            broadcaster = getattr(self.app.state, "broadcaster", None)
            if vsock.page is not None:
                self.app.state.files.disconnect(vsock.page, vsock)
            elif broadcaster is not None:
                broadcaster.disconnect(vsock.session_id, vsock)
            worker = vsock.worker_task
            if worker is not None and not worker.done() and worker is not asyncio.current_task():
                worker.cancel()

    def _close_channel_local(self, peer_id: str, channel_id: str) -> None:
        self._unregister_channel_local(peer_id, channel_id)

    def _cancel_peer_http_tasks(self, peer_id: str) -> list[asyncio.Task[Any]]:
        cancelled: list[asyncio.Task[Any]] = []
        for key in list(self._http_tasks.keys()):
            if key[1] == peer_id:
                bucket = self._http_tasks.pop(key, set())
                for task in bucket:
                    self._total_http_tasks = max(0, self._total_http_tasks - 1)
                    if not task.done():
                        task.cancel()
                        cancelled.append(task)
        return cancelled

    def _cleanup_peer(self, peer_id: str, *, reset_cipher: bool = True) -> None:
        channel_ids = list(self._peer_channels.pop(peer_id, set()))
        for channel_id in channel_ids:
            self._close_channel_local(peer_id, channel_id)
        self._cancel_peer_http_tasks(peer_id)
        if reset_cipher:
            self.cipher.reset_peer(peer_id)

    def _cleanup_all_peers(self) -> list[asyncio.Task[Any]]:
        tasks_to_drain: list[asyncio.Task[Any]] = []
        for vsock in list(self._channels.values()):
            if vsock.worker_task is not None and not vsock.worker_task.done():
                tasks_to_drain.append(vsock.worker_task)
        for peer_id in list(self._peer_channels.keys()):
            self._cleanup_peer(peer_id)
        for key in list(self._http_tasks.keys()):
            bucket = self._http_tasks.pop(key, set())
            for task in bucket:
                if not task.done():
                    task.cancel()
                    tasks_to_drain.append(task)
        self._total_http_tasks = 0
        self._channels.clear()
        self._peer_channels.clear()
        self.cipher.reset_all()
        return tasks_to_drain

    async def _cleanup_all_peers_async(self) -> None:
        tasks_to_drain = self._cleanup_all_peers()
        if tasks_to_drain:
            await asyncio.gather(*tasks_to_drain, return_exceptions=True)
