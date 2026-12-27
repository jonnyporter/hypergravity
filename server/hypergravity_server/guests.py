"""Single-session guest links, encrypted PSK storage, scrubbing, and suggestion review."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import aiosqlite
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketDisconnected
from pydantic import BaseModel, Field

from . import words
from .agent import AgentRunner
from .computer.tools import COMPUTER_TOOLS
from .config import ServerConfig, encode_key
from .db import Database, utc_now
from .devices import Devices, secret_id
from .files.hiding import looks_secret, without_secrets
from .files.keeping import key_of_this_mac
from .models import ChatMessage, SessionSummary, ToolCallItem
from .rights import allow, require_rights, writable_session
from .tools import get_workspace_git_changes
from .work_keeper import WorkKeeper

logger = logging.getLogger("hypergravity.guests")

TTL_SECONDS: dict[str, int] = {
    "day": 86_400,
    "week": 7 * 86_400,
}
MAX_SUGGESTION_CHARS = 4000
SUGGESTIONS_PER_MINUTE = 10
RATE_WINDOW_SECONDS = 60.0

_PSK_VERSION = b"\x01"
_PSK_KEY_BYTES = 32
_PSK_NONCE_BYTES = 12
_PSK_TAG_BYTES = 16
_LABEL_LIMIT = 60
_WS_QUEUE_MAXSIZE = 256
_WS_SEND_TIMEOUT_SECONDS = 5.0
_MAX_DELTA_BUFFER = 4096
_REVOKE_CONCURRENCY = 4
_STARTUP_REVOKE_TIMEOUT = 2.0
_UNSET = object()
_SHELL_SPLIT_RE = re.compile(r"""[\s;|&<>()=:'"`]+""")
_SENSITIVE_TOOLS = frozenset(
    {
        "read_file",
        "edit_file",
        "write_file",
        "run_command",
        "search_files",
        "find_files",
        "git_diff",
    }
)
_AGENT_REFUSAL_MESSAGES: dict[str, int] = {
    "Session is stopping. Try again in a moment.": 409,
    "This session is already working. Queue a message or interrupt the session.": 409,
    "Session not found.": 404,
}
_ACCEPT_TRACKER: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "_hg_guest_accept_tracker", default=None
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS guest_links (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    ttl TEXT NOT NULL,
    secret_id TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL,
    proof_hash TEXT NOT NULL,
    psk_enc BLOB NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_guest_links_session
    ON guest_links(session_id);

CREATE TABLE IF NOT EXISTS guest_suggestions (
    id TEXT PRIMARY KEY,
    guest_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    FOREIGN KEY (guest_id) REFERENCES guest_links(id) ON DELETE CASCADE,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_guest_suggestions_session_status
    ON guest_suggestions(session_id, status);
"""

_ALLOWED_GUEST_EVENTS = frozenset(
    {
        "content_delta",
        "reasoning_delta",
        "message_created",
        "message_updated",
        "message_completed",
        "status",
        "work_updated",
        "turn_completed",
        "guest_suggestion_created",
        "guest_suggestion_updated",
    }
)


class GuestError(Exception):
    """Structured error raised by guest operations for route handlers."""

    def __init__(
        self, status_code: int, detail: str, *, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.headers = headers


class CreateGuestRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=100)
    ttl: Literal["day", "week"] = "day"
    label: str = Field(default="", max_length=_LABEL_LIMIT)


class GuestSuggestionRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_SUGGESTION_CHARS)


class ReviewSuggestionRequest(BaseModel):
    action: Literal["accept", "dismiss"]


@dataclass
class _CachedGuest:
    id: str
    session_id: str
    secret_id: bytes
    token_hash: str
    proof_hash: str
    psk_enc: bytes
    expires_ts: float


class _GuestSocket:
    """Bounded queue for one `/ws/guest` socket so slow guests never stall a session."""

    def __init__(
        self,
        guest_id: str,
        session_id: str,
        ws: WebSocket,
        on_dead: Callable[[_GuestSocket], None],
    ) -> None:
        self.guest_id = guest_id
        self.session_id = session_id
        self.ws = ws
        self.on_dead = on_dead
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=_WS_QUEUE_MAXSIZE)
        self.delta_buffers: dict[tuple[str, Any], str] = {}
        self.closed = False
        self.task = asyncio.create_task(self._pump(), name=f"hg-ws-guest-{guest_id}")

    async def _pump(self) -> None:
        try:
            while not self.closed:
                event = await self.queue.get()
                try:
                    await asyncio.wait_for(
                        self.ws.send_json(event), timeout=_WS_SEND_TIMEOUT_SECONDS
                    )
                except Exception:
                    self.closed = True
                    with suppress(Exception):
                        await asyncio.wait_for(self.ws.close(code=1013), timeout=1.0)
                    self.on_dead(self)
                    return
        except asyncio.CancelledError:
            return

    def enqueue(self, event: dict[str, Any]) -> bool:
        if self.closed:
            return False
        try:
            self.queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            self.closed = True
            self.task.cancel()
            return False

    def stop(self) -> None:
        self.closed = True
        if not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _psk_aad(guest_id: str) -> bytes:
    return _PSK_VERSION + b"guest-psk:" + guest_id.encode("ascii")


def _seal_psk(guest_id: str, psk: bytes, *, key: bytes) -> bytes:
    if len(key) != _PSK_KEY_BYTES:
        raise ValueError("Key must be 32 bytes")
    nonce = os.urandom(_PSK_NONCE_BYTES)
    return _PSK_VERSION + nonce + AESGCM(key).encrypt(nonce, psk, _psk_aad(guest_id))


def _open_psk(guest_id: str, blob: bytes, *, key: bytes) -> bytes | None:
    if len(key) != _PSK_KEY_BYTES:
        return None
    min_len = len(_PSK_VERSION) + _PSK_NONCE_BYTES + _PSK_TAG_BYTES
    if len(blob) < min_len or not blob.startswith(_PSK_VERSION):
        return None
    nonce_end = len(_PSK_VERSION) + _PSK_NONCE_BYTES
    nonce, ciphertext = blob[len(_PSK_VERSION) : nonce_end], blob[nonce_end:]
    try:
        psk = AESGCM(key).decrypt(nonce, ciphertext, _psk_aad(guest_id))
    except InvalidTag:
        return None
    return psk if len(psk) == _PSK_KEY_BYTES else None


def _clean_label(raw: str) -> str:
    collapsed = re.sub(r"\s+", " ", raw).strip()
    return "".join(ch for ch in collapsed if ch.isprintable())[:_LABEL_LIMIT].strip()


def _clean_suggestion(raw: str) -> str:
    filtered = "".join(ch for ch in raw if ch.isprintable() or ch in "\n\t")
    return filtered.strip()


def _format_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso_ts(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def _build_link(
    relay_url: str,
    *,
    room_id: str,
    guest_proof: str,
    mac_pub: str,
    guest_id: str,
    noise_psk: str,
) -> str:
    fragment = f"{room_id}.{guest_proof}.{mac_pub}.{guest_id}.{noise_psk}"
    return f"{relay_url.rstrip('/')}/guest#{fragment}"


def _uses_env_key_mode() -> bool:
    return bool(
        os.environ.get("HYPERGRAVITY_KEEP_KEY")
        or os.environ.get("HYPERGRAVITY_DB")
        or os.environ.get("HYPERGRAVITY_CONFIG")
    )


def _is_secret_pattern(value: str) -> bool:
    cleaned = value.strip("*? ")
    return looks_secret(value) or (bool(cleaned) and looks_secret(cleaned))


def _is_secret_tool_call(name: str, arguments_json: str) -> bool:
    if name in COMPUTER_TOOLS:
        return True
    try:
        args = json.loads(arguments_json or "{}")
    except ValueError:
        return name in _SENSITIVE_TOOLS
    if not isinstance(args, dict):
        return name in _SENSITIVE_TOOLS
    for key in ("path", "file", "to", "glob", "pattern"):
        val = args.get(key)
        if isinstance(val, str) and _is_secret_pattern(val):
            return True
    if name == "search_files":
        query = args.get("query")
        if isinstance(query, str) and _is_secret_pattern(query):
            return True
    if name == "run_command":
        command = args.get("command")
        if not isinstance(command, str):
            return True
        if any(_is_secret_pattern(tok) for tok in _SHELL_SPLIT_RE.split(command) if tok):
            return True
    return False


async def _table_exists(conn: aiosqlite.Connection, name: str) -> bool:
    async with conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ) as cur:
        return await cur.fetchone() is not None


class Guests:
    """Manages guest links, active Noise credentials, scrubbed views, and suggestions."""

    def __init__(
        self,
        *,
        db: Database,
        config: ServerConfig,
        devices: Devices,
        relay: Any,
        agent: AgentRunner,
        work: WorkKeeper,
    ) -> None:
        self._db = db
        self._config = config
        self._devices = devices
        self._relay = relay
        self._agent = agent
        self._work = work
        self._schema_lock = asyncio.Lock()
        self._schema_ready = False
        self._by_id: dict[str, _CachedGuest] = {}
        self._by_secret_id: dict[bytes, _CachedGuest] = {}
        self._rate_hits: dict[str, deque[float]] = {}
        self._sockets_by_guest: dict[str, set[_GuestSocket]] = {}
        self._sockets_by_session: dict[str, set[_GuestSocket]] = {}
        self._cleanup_tasks: set[asyncio.Task[None]] = set()
        self._startup_revoke_tasks: set[asyncio.Task[None]] = set()
        self._cached_key: bytes | None = None
        devices.guest_check = self.check_secret_id
        devices.guest_verify = self.verify_introduction

    async def start(self) -> None:
        """Load active guest links if the lazy table already exists from an earlier run."""
        now_ts = time.time()
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            if not await _table_exists(conn, "guest_links"):
                return
            self._schema_ready = await _table_exists(conn, "guest_suggestions")
            async with conn.execute(
                """
                SELECT gl.id, gl.session_id, gl.secret_id, gl.token_hash,
                       gl.proof_hash, gl.psk_enc, gl.expires_at
                FROM guest_links gl
                JOIN sessions s ON s.id = gl.session_id AND s.deleted_at IS NULL
                WHERE gl.revoked_at IS NULL
                """
            ) as cur:
                rows = await cur.fetchall()
        loaded = False
        for row in rows:
            try:
                expires_ts = _parse_iso_ts(str(row["expires_at"]))
                sid_bytes = bytes.fromhex(str(row["secret_id"]))
            except ValueError:
                continue
            if now_ts >= expires_ts:
                continue
            self._cache_entry(
                _CachedGuest(
                    id=str(row["id"]),
                    session_id=str(row["session_id"]),
                    secret_id=sid_bytes,
                    token_hash=str(row["token_hash"]),
                    proof_hash=str(row["proof_hash"]),
                    psk_enc=bytes(row["psk_enc"]),
                    expires_ts=expires_ts,
                )
            )
            loaded = True
        if loaded and not _uses_env_key_mode():
            # Warm the Keychain key off the event loop so Noise handshakes never block it.
            self._cached_key = await asyncio.to_thread(key_of_this_mac, create=False)

    async def ensure_schema(self) -> None:
        """Create guest tables lazily on first write."""
        if self._schema_ready:
            return
        async with self._schema_lock:
            if self._schema_ready:
                return

            async def _op() -> None:
                async with self._db._connect() as conn:
                    await conn.executescript(_SCHEMA_SQL)
                    await self._db._configure_conn(conn)
                    await conn.commit()

            await self._db._run_write(_op)
            self._schema_ready = True

    def _cache_entry(self, entry: _CachedGuest) -> None:
        self._by_id[entry.id] = entry
        self._by_secret_id[entry.secret_id] = entry

    def _drop_cached(self, guest_id: str) -> _CachedGuest | None:
        entry = self._by_id.pop(guest_id, None)
        if entry is not None:
            if self._by_secret_id.get(entry.secret_id) is entry:
                del self._by_secret_id[entry.secret_id]
        self._rate_hits.pop(guest_id, None)
        return entry

    # ------------------------------------------------------- Noise callbacks

    def check_secret_id(self, payload: bytes) -> tuple[str, bytes] | None:
        """Match a Noise handshake payload to an active guest link without creating keys."""
        entry = self._by_secret_id.get(payload)
        if entry is None:
            return None
        if time.time() >= entry.expires_ts:
            self._drop_cached(entry.id)
            return None
        key = key_of_this_mac(create=False) if _uses_env_key_mode() else self._cached_key
        if key is None:
            return None
        psk = _open_psk(entry.id, entry.psk_enc, key=key)
        if psk is None or not hmac.compare_digest(secret_id(psk), payload):
            return None
        return entry.id, psk

    def verify_introduction(
        self, guest_id: str, secret: bytes, about: dict[str, Any]
    ) -> bool:
        """Verify guest link token and optional guest ID inside the encrypted Noise channel."""
        entry = self._by_id.get(guest_id)
        if entry is None:
            return False
        if time.time() >= entry.expires_ts:
            self._drop_cached(guest_id)
            return False
        if not hmac.compare_digest(secret_id(secret), entry.secret_id):
            return False
        about_gid = about.get("guest_id")
        if about_gid is not None and (
            not isinstance(about_gid, str) or not hmac.compare_digest(about_gid, guest_id)
        ):
            return False
        token = about.get("token")
        if not isinstance(token, str) or not token:
            return False
        return hmac.compare_digest(_sha256_hex(token), entry.token_hash)

    # ------------------------------------------------------------- link CRUD

    async def _revoke_shielded(self, proof_hash: str, *, relay: Any = _UNSET) -> None:
        target = self._relay if relay is _UNSET else relay
        if target is None:
            return

        async def _run() -> None:
            with suppress(Exception):
                await target.revoke_guest_proof(proof_hash)

        task = asyncio.create_task(_run())
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            with suppress(asyncio.CancelledError):
                await task
            raise

    async def create_link(
        self,
        *,
        session_id: str,
        ttl: Literal["day", "week"],
        label: str = "",
    ) -> dict[str, Any]:
        session = await self._db.get_session(session_id)
        if session is None:
            raise GuestError(404, "Session not found")

        relay_url = self._relay.url
        relay_enabled = getattr(self._relay, "enabled", bool(relay_url))
        if not relay_url or not relay_enabled:
            raise GuestError(503, words.GUEST_RELAY_OFF)

        key = await asyncio.to_thread(key_of_this_mac, create=True)
        if key is None:
            raise GuestError(503, words.GUEST_KEYCHAIN_UNAVAILABLE)
        if not _uses_env_key_mode():
            self._cached_key = key

        room_id = self._config.wormhole_room_id
        mac_pub = self._devices.public_key
        old_relay = getattr(self._relay, "active_relay", None)

        def _rotated() -> bool:
            return (
                self._config.wormhole_room_id != room_id
                or self._devices.public_key != mac_pub
            )

        def _revoke_target() -> Any:
            if _rotated() and old_relay is not None:
                return old_relay
            return self._relay

        clean_label = _clean_label(label)
        guest_id = secrets.token_hex(8)
        guest_proof = encode_key(secrets.token_bytes(32))
        noise_psk_bytes = secrets.token_bytes(32)
        noise_psk = encode_key(noise_psk_bytes)
        sid_bytes = secret_id(noise_psk_bytes)
        token_hash = _sha256_hex(guest_proof)
        proof_hash = _sha256_hex(guest_proof)
        psk_enc = _seal_psk(guest_id, noise_psk_bytes, key=key)

        created_ts = time.time()
        expires_ts = created_ts + TTL_SECONDS[ttl]
        created_at = _format_utc(created_ts)
        expires_at = _format_utc(expires_ts)

        reg_status = await self._relay.register_guest_proof(
            proof_hash, expires_at=int(expires_ts)
        )
        if reg_status == "unavailable":
            raise GuestError(503, words.GUEST_RELAY_OFF)
        if reg_status != "registered":
            raise GuestError(503, words.GUEST_RELAY_UNAVAILABLE)
        if _rotated():
            await self._revoke_shielded(proof_hash, relay=_revoke_target())
            raise GuestError(409, words.GUEST_PAIRING_ROTATED)

        async def _op() -> str:
            async with self._db._connect(isolation_level=None) as conn:
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    # Reject sessions soft-deleted while relay proof registration was in flight.
                    async with conn.execute(
                        "SELECT 1 FROM sessions WHERE id = ? AND deleted_at IS NULL",
                        (session_id,),
                    ) as cur:
                        if await cur.fetchone() is None:
                            await conn.execute("ROLLBACK")
                            return "missing"
                    if _rotated():
                        await conn.execute("ROLLBACK")
                        return "rotated"
                    await conn.execute(
                        """
                        INSERT INTO guest_links (
                            id, session_id, label, ttl, secret_id, token_hash,
                            proof_hash, psk_enc, created_at, expires_at, revoked_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                        """,
                        (
                            guest_id,
                            session_id,
                            clean_label,
                            ttl,
                            sid_bytes.hex(),
                            token_hash,
                            proof_hash,
                            psk_enc,
                            created_at,
                            expires_at,
                        ),
                    )
                    await conn.execute("COMMIT")
                    return "ok"
                except BaseException:
                    with suppress(Exception):
                        await conn.execute("ROLLBACK")
                    raise

        try:
            await self.ensure_schema()
            insert_outcome = await self._db._run_write(_op)
            if insert_outcome == "missing":
                raise GuestError(404, "Session not found")
            if insert_outcome == "rotated":
                raise GuestError(409, words.GUEST_PAIRING_ROTATED)
        except BaseException:
            await self._revoke_shielded(proof_hash, relay=_revoke_target())
            raise

        if _rotated():
            await self._mark_revoked_local(guest_id)
            await self._revoke_shielded(proof_hash, relay=_revoke_target())
            raise GuestError(409, words.GUEST_PAIRING_ROTATED)

        self._cache_entry(
            _CachedGuest(
                id=guest_id,
                session_id=session_id,
                secret_id=sid_bytes,
                token_hash=token_hash,
                proof_hash=proof_hash,
                psk_enc=psk_enc,
                expires_ts=expires_ts,
            )
        )
        link = _build_link(
            relay_url,
            room_id=room_id,
            guest_proof=guest_proof,
            mac_pub=mac_pub,
            guest_id=guest_id,
            noise_psk=noise_psk,
        )
        return {
            "id": guest_id,
            "session_id": session_id,
            "session_title": session.title,
            "label": clean_label,
            "ttl": ttl,
            "created_at": created_at,
            "expires_at": expires_at,
            "revoked_at": None,
            "active": True,
            "connected": False,
            "pending_suggestions": 0,
            "relay_registered": True,
            "link": link,
        }

    async def _mark_revoked_local(self, guest_id: str) -> None:
        revoked_at = utc_now()

        async def _op() -> None:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                if not await _table_exists(conn, "guest_links"):
                    return
                await conn.execute(
                    "UPDATE guest_links SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ?",
                    (revoked_at, guest_id),
                )
                await conn.commit()

        await self._db._run_write(_op)

    def _is_connected(self, guest_id: str) -> bool:
        return self._devices.is_guest_connected(guest_id) or bool(
            self._sockets_by_guest.get(guest_id)
        )

    async def list_links(self) -> list[dict[str, Any]]:
        now = utc_now()
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            if not await _table_exists(conn, "guest_links"):
                return []
            has_suggestions = await _table_exists(conn, "guest_suggestions")
            if has_suggestions:
                sql = """
                    SELECT gl.id, gl.session_id, gl.label, gl.ttl,
                           gl.created_at, gl.expires_at, gl.revoked_at,
                           s.title AS session_title,
                           (
                               SELECT COUNT(*) FROM guest_suggestions gs
                               WHERE gs.guest_id = gl.id AND gs.status = 'pending'
                           ) AS pending_suggestions
                    FROM guest_links gl
                    LEFT JOIN sessions s ON s.id = gl.session_id AND s.deleted_at IS NULL
                    WHERE gl.revoked_at IS NULL
                    ORDER BY gl.created_at DESC, gl.rowid DESC
                """
            else:
                sql = """
                    SELECT gl.id, gl.session_id, gl.label, gl.ttl,
                           gl.created_at, gl.expires_at, gl.revoked_at,
                           s.title AS session_title,
                           0 AS pending_suggestions
                    FROM guest_links gl
                    LEFT JOIN sessions s ON s.id = gl.session_id AND s.deleted_at IS NULL
                    WHERE gl.revoked_at IS NULL
                    ORDER BY gl.created_at DESC, gl.rowid DESC
                """
            async with conn.execute(sql) as cur:
                rows = await cur.fetchall()
        links: list[dict[str, Any]] = []
        for row in rows:
            gid = str(row["id"])
            title = row["session_title"]
            expires_at = str(row["expires_at"])
            active = title is not None and row["revoked_at"] is None and expires_at > now
            links.append(
                {
                    "id": gid,
                    "session_id": str(row["session_id"]),
                    "session_title": str(title) if title is not None else "",
                    "label": str(row["label"]),
                    "ttl": str(row["ttl"]),
                    "created_at": str(row["created_at"]),
                    "expires_at": expires_at,
                    "revoked_at": row["revoked_at"],
                    "active": active,
                    "connected": self._is_connected(gid),
                    "pending_suggestions": int(row["pending_suggestions"] or 0),
                }
            )
        return links

    async def get_active_guest(self, guest_id: str) -> dict[str, Any] | None:
        now = utc_now()
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            if not await _table_exists(conn, "guest_links"):
                return None
            async with conn.execute(
                """
                SELECT id, session_id, label, ttl, created_at, expires_at, revoked_at
                FROM guest_links
                WHERE id = ?
                """,
                (guest_id,),
            ) as cur:
                row = await cur.fetchone()
        if row is None or row["revoked_at"] is not None or str(row["expires_at"]) <= now:
            self._drop_cached(guest_id)
            return None
        return {
            "id": str(row["id"]),
            "session_id": str(row["session_id"]),
            "label": str(row["label"]),
            "ttl": str(row["ttl"]),
            "created_at": str(row["created_at"]),
            "expires_at": str(row["expires_at"]),
        }

    async def revoke_link(self, guest_id: str) -> dict[str, Any] | None:
        revoked_now = utc_now()

        async def _op() -> tuple[str, str] | None:
            async with self._db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._db._configure_conn(conn)
                if not await _table_exists(conn, "guest_links"):
                    return None
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT proof_hash, revoked_at FROM guest_links WHERE id = ?",
                        (guest_id,),
                    ) as cur:
                        row = await cur.fetchone()
                    if row is None:
                        await conn.execute("ROLLBACK")
                        return None
                    proof_hash = str(row["proof_hash"])
                    revoked_at = (
                        str(row["revoked_at"]) if row["revoked_at"] is not None else revoked_now
                    )
                    if row["revoked_at"] is None:
                        await conn.execute(
                            "UPDATE guest_links SET revoked_at = ? WHERE id = ?",
                            (revoked_at, guest_id),
                        )
                    await conn.execute("COMMIT")
                    return proof_hash, revoked_at
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        result = await self._db._run_write(_op)
        if result is None:
            return None
        proof_hash, revoked_at = result
        self._drop_cached(guest_id)
        await self._close_guest_sockets(guest_id)
        self._devices.end_guest(guest_id)
        relay_revoked = await self._relay.revoke_guest_proof(proof_hash)
        return {
            "id": guest_id,
            "revoked": True,
            "revoked_at": revoked_at,
            "relay_revoked": relay_revoked,
        }

    async def collect_session_proof_hashes(self, session_id: str) -> list[str]:
        hashes = {
            entry.proof_hash
            for entry in self._by_id.values()
            if entry.session_id == session_id
        }
        async with self._db._connect() as conn:
            await self._db._configure_conn(conn)
            if await _table_exists(conn, "guest_links"):
                async with conn.execute(
                    "SELECT proof_hash FROM guest_links WHERE session_id = ? AND revoked_at IS NULL",
                    (session_id,),
                ) as cur:
                    for row in await cur.fetchall():
                        hashes.add(str(row[0]))
        return list(hashes)

    async def revoke_all(self, *, relay: Any = _UNSET) -> list[str]:
        """Revoke every unrevoked guest link locally and against the given relay room."""
        revoked_now = utc_now()
        cached_ids = list(self._by_id)
        cached_hashes = [entry.proof_hash for entry in self._by_id.values()]

        async def _op() -> list[str]:
            async with self._db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._db._configure_conn(conn)
                if not await _table_exists(conn, "guest_links"):
                    return []
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT proof_hash FROM guest_links WHERE revoked_at IS NULL"
                    ) as cur:
                        rows = await cur.fetchall()
                    hashes = [str(row["proof_hash"]) for row in rows]
                    if hashes:
                        await conn.execute(
                            "UPDATE guest_links SET revoked_at = ? WHERE revoked_at IS NULL",
                            (revoked_now,),
                        )
                    await conn.execute("COMMIT")
                    return hashes
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        db_hashes = await self._db._run_write(_op)
        all_hashes = list(dict.fromkeys([*cached_hashes, *db_hashes]))
        self._by_id.clear()
        self._by_secret_id.clear()
        self._rate_hits.clear()
        for gid in list(self._sockets_by_guest):
            await self._close_guest_sockets(gid)
        for gid in set(cached_ids) | set(self._devices._guests):
            self._devices.end_guest(gid)
        await self.revoke_proof_hashes(
            all_hashes, relay=relay, timeout=_STARTUP_REVOKE_TIMEOUT
        )
        return all_hashes

    async def revoke_proof_hashes(
        self,
        proof_hashes: Iterable[str],
        *,
        relay: Any = _UNSET,
        timeout: float | None = None,
    ) -> None:
        unique = list(dict.fromkeys(proof_hashes))
        if not unique:
            return
        target = self._relay if relay is _UNSET else relay
        if target is None:
            return
        sem = asyncio.Semaphore(_REVOKE_CONCURRENCY)

        async def _revoke_one(proof_hash: str) -> None:
            async with sem:
                with suppress(Exception):
                    coro = target.revoke_guest_proof(proof_hash)
                    if timeout is not None:
                        await asyncio.wait_for(coro, timeout=timeout)
                    else:
                        await coro

        await asyncio.gather(*(_revoke_one(h) for h in unique))

    def schedule_revoke_proof_hashes(
        self, proof_hashes: Iterable[str]
    ) -> asyncio.Task[None] | None:
        """Revoke startup proof hashes in the background so serving never stalls on the relay."""
        unique = list(dict.fromkeys(proof_hashes))
        if not unique:
            return None

        async def _run() -> None:
            with suppress(Exception):
                await self.revoke_proof_hashes(unique, timeout=_STARTUP_REVOKE_TIMEOUT)

        task = asyncio.create_task(_run(), name="hg-guest-revoke-startup")
        self._startup_revoke_tasks.add(task)
        self._cleanup_tasks.add(task)

        def _done(done_task: asyncio.Task[None]) -> None:
            self._startup_revoke_tasks.discard(done_task)
            self._cleanup_tasks.discard(done_task)

        task.add_done_callback(_done)
        return task

    async def on_session_deleted(
        self,
        session_id: str,
        *,
        proof_hashes: Iterable[str] = (),
        revoke_now: bool = True,
    ) -> list[str]:
        matching = [
            entry for entry in list(self._by_id.values()) if entry.session_id == session_id
        ]
        all_hashes = list(
            dict.fromkeys([*proof_hashes, *(entry.proof_hash for entry in matching)])
        )
        for entry in matching:
            self._drop_cached(entry.id)
            await self._close_guest_sockets(entry.id)
            self._devices.end_guest(entry.id)
        if revoke_now:
            await self.revoke_proof_hashes(all_hashes)
        return all_hashes

    # ------------------------------------------------------------- scrubbing

    async def prepare_nets(self, session: SessionSummary) -> None:
        """Load current project secret values before scrubbing any guest-visible data."""
        record = self._work.record_of(session.id)
        raw_repos = getattr(record, "repos", None) if record is not None else None
        repos = list(raw_repos) if raw_repos else []
        candidates: list[str | None] = [session.workspace_path, session.copy_of]
        ro_candidates: list[str | None] = []
        for repo in repos:
            target = ro_candidates if getattr(repo, "read_only", False) else candidates
            target.extend((getattr(repo, "folder", None), getattr(repo, "path", None)))
        if record is not None:
            candidates.append(getattr(record, "project", None))
        folders = tuple(
            dict.fromkeys(
                folder for folder in candidates if folder and os.path.isdir(folder)
            )
        )
        ro_folders = tuple(
            dict.fromkeys(
                folder for folder in ro_candidates if folder and os.path.isdir(folder)
            )
        )
        if folders or ro_folders:
            await self._agent.nets.begin(
                session.id, *folders, read_only_folders=ro_folders
            )

    def scrub_text(self, session_id: str, text: str) -> str:
        if not text:
            return text
        return without_secrets(str(self._agent.nets.out_of(session_id, text)))

    def _scrub_value(self, session_id: str, value: Any) -> Any:
        if isinstance(value, str):
            return self.scrub_text(session_id, value)
        if isinstance(value, dict):
            return {str(k): self._scrub_value(session_id, v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._scrub_value(session_id, item) for item in value]
        return value

    def _scrub_arguments_json(self, session_id: str, raw: str) -> str:
        if not raw:
            return raw
        try:
            parsed = json.loads(raw)
        except ValueError:
            return self.scrub_text(session_id, raw)
        return json.dumps(self._scrub_value(session_id, parsed), ensure_ascii=False)

    def _scrub_tool_call(self, session_id: str, tc: ToolCallItem | dict[str, Any]) -> dict[str, Any]:
        if isinstance(tc, ToolCallItem):
            tc_id, name, status = tc.id, tc.name, tc.status
            arguments_json = tc.arguments_json
            diff_preview, output = tc.diff_preview, tc.output
        else:
            tc_id = str(tc.get("id") or "")
            name = str(tc.get("name") or "")
            status = str(tc.get("status") or "")
            arguments_json = str(tc.get("arguments_json") or "")
            diff_preview = tc.get("diff_preview")
            output = tc.get("output")
        if _is_secret_tool_call(name, arguments_json):
            return {
                "id": tc_id,
                "name": name,
                "arguments_json": "{}",
                "status": status,
                "diff_preview": None,
                "output": None,
            }
        return {
            "id": tc_id,
            "name": name,
            "arguments_json": self._scrub_arguments_json(session_id, arguments_json),
            "status": status,
            "diff_preview": (
                self.scrub_text(session_id, str(diff_preview))
                if diff_preview is not None
                else None
            ),
            "output": (
                self.scrub_text(session_id, str(output)) if output is not None else None
            ),
        }

    def scrub_message(
        self, session_id: str, msg: ChatMessage | dict[str, Any]
    ) -> dict[str, Any]:
        """Scrub a message for guest output, including user messages, and drop private fields."""
        if isinstance(msg, ChatMessage):
            msg_id, role = msg.id, msg.role
            content, reasoning = msg.content, msg.reasoning_content
            thinking_seconds = msg.thinking_seconds
            tool_calls = msg.tool_calls
            agent_mode, created_at = msg.agent_mode, msg.created_at
        else:
            msg_id = str(msg.get("id") or "")
            role = str(msg.get("role") or "")
            content = str(msg.get("content") or "")
            raw_reasoning = msg.get("reasoning_content")
            reasoning = str(raw_reasoning) if raw_reasoning is not None else None
            thinking_seconds = msg.get("thinking_seconds")
            tool_calls = msg.get("tool_calls") or []
            agent_mode = msg.get("agent_mode")
            created_at = str(msg.get("created_at") or "")
        return {
            "id": msg_id,
            "session_id": session_id,
            "role": role,
            "content": self.scrub_text(session_id, content),
            "reasoning_content": (
                self.scrub_text(session_id, reasoning) if reasoning is not None else None
            ),
            "thinking_seconds": thinking_seconds,
            "tool_calls": [
                self._scrub_tool_call(session_id, tc)
                for tc in tool_calls
                if isinstance(tc, (ToolCallItem, dict))
            ],
            "agent_mode": agent_mode,
            "created_at": created_at,
        }

    def _scrub_suggestion_dict(
        self, session_id: str, suggestion: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "id": str(suggestion.get("id") or ""),
            "guest_id": str(suggestion.get("guest_id") or ""),
            "session_id": session_id,
            "label": self.scrub_text(session_id, str(suggestion.get("label") or "")),
            "text": self.scrub_text(session_id, str(suggestion.get("text") or "")),
            "status": str(suggestion.get("status") or ""),
            "created_at": str(suggestion.get("created_at") or ""),
            "resolved_at": suggestion.get("resolved_at"),
        }

    def _scrub_work(self, session_id: str, work: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(work, dict):
            return None
        return {
            "state": work.get("state"),
            "why": self.scrub_text(session_id, str(work.get("why") or "")),
            "line": self.scrub_text(session_id, str(work.get("line") or "")),
        }

    # ------------------------------------------------------------ guest views

    async def get_guest_view(self, guest_id: str) -> dict[str, Any]:
        guest = await self.get_active_guest(guest_id)
        if guest is None:
            raise GuestError(403, words.GUEST_NO_ACCESS)
        session = await self._db.get_session(guest["session_id"])
        if session is None:
            raise GuestError(404, "Session not found")
        await self.prepare_nets(session)
        shown = self._work.with_work(self._agent.with_status(session))
        messages = await self._db.list_messages(session.id)
        own_suggestions = await self.list_suggestions(
            session.id, guest_id=guest_id, include_resolved=True
        )
        work_view = (
            self._scrub_work(session.id, shown.work.model_dump())
            if shown.work is not None
            else None
        )
        return {
            "guest": {
                "id": guest["id"],
                "label": guest["label"],
                "expires_at": guest["expires_at"],
            },
            "session": {
                "id": session.id,
                "title": self.scrub_text(session.id, session.title),
                "agent_id": session.agent_id,
                "model_id": session.model_id,
                "agent_mode": session.agent_mode,
                "is_active": shown.is_active,
                "active_state": shown.active_state,
                "created_at": session.created_at,
                "updated_at": session.updated_at,
                "plan_steps": [
                    {
                        "title": self.scrub_text(session.id, step.title),
                        "status": step.status,
                    }
                    for step in session.plan_steps
                ],
                "current_focus": (
                    self.scrub_text(session.id, session.current_focus)
                    if session.current_focus
                    else None
                ),
                "work": work_view,
            },
            "messages": [self.scrub_message(session.id, msg) for msg in messages],
            "suggestions": [
                self._scrub_suggestion_dict(session.id, item) for item in own_suggestions
            ],
        }

    async def get_guest_changes(self, guest_id: str) -> dict[str, Any]:
        guest = await self.get_active_guest(guest_id)
        if guest is None:
            raise GuestError(403, words.GUEST_NO_ACCESS)
        session = await self._db.get_session(guest["session_id"])
        if session is None:
            raise GuestError(404, "Session not found")
        await self.prepare_nets(session)
        try:
            changes = await get_workspace_git_changes(session.workspace_path)
        except RuntimeError as exc:
            raise GuestError(500, str(exc)) from exc
        branch = changes.get("branch")
        files: list[dict[str, str]] = []
        for item in changes.get("files", []):
            path = str(item.get("path") or "")
            if looks_secret(path):
                continue
            files.append(
                {
                    "path": self.scrub_text(session.id, path),
                    "status": str(item.get("status") or ""),
                    "diff": self.scrub_text(session.id, str(item.get("diff") or "")),
                }
            )
        return {
            "is_git_repo": bool(changes.get("is_git_repo")),
            "branch": self.scrub_text(session.id, branch) if isinstance(branch, str) else None,
            "files": files,
        }

    # ------------------------------------------------------------ suggestions

    def _check_rate_limit(self, guest_id: str) -> int | None:
        now = time.monotonic()
        cutoff = now - RATE_WINDOW_SECONDS
        bucket = self._rate_hits.setdefault(guest_id, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= SUGGESTIONS_PER_MINUTE:
            return int(max(1.0, bucket[0] + RATE_WINDOW_SECONDS - now + 0.999))
        bucket.append(now)
        return None

    @staticmethod
    def _row_to_suggestion(row: aiosqlite.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "guest_id": str(row["guest_id"]),
            "session_id": str(row["session_id"]),
            "label": str(row["label"]),
            "text": str(row["text"]),
            "status": str(row["status"]),
            "created_at": str(row["created_at"]),
            "resolved_at": row["resolved_at"],
        }

    async def list_suggestions(
        self,
        session_id: str,
        *,
        guest_id: str | None = None,
        include_resolved: bool = False,
    ) -> list[dict[str, Any]]:
        async with self._db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self._db._configure_conn(conn)
            if not await _table_exists(conn, "guest_suggestions"):
                return []
            clauses = ["session_id = ?"]
            params: list[Any] = [session_id]
            if guest_id is not None:
                clauses.append("guest_id = ?")
                params.append(guest_id)
            if not include_resolved:
                clauses.append("status = 'pending'")
            where = " AND ".join(clauses)
            async with conn.execute(
                f"""
                SELECT * FROM guest_suggestions
                WHERE {where}
                ORDER BY created_at ASC, rowid ASC
                """,
                params,
            ) as cur:
                rows = await cur.fetchall()
        return [self._row_to_suggestion(row) for row in rows]

    async def create_suggestion(self, guest_id: str, raw_text: str) -> dict[str, Any]:
        guest = await self.get_active_guest(guest_id)
        if guest is None:
            raise GuestError(403, words.GUEST_NO_ACCESS)
        session = await self._db.get_session(guest["session_id"])
        if session is None:
            raise GuestError(404, "Session not found")
        cleaned = _clean_suggestion(raw_text)
        if not cleaned:
            raise GuestError(400, words.GUEST_SUGGESTION_EMPTY)
        retry_after = self._check_rate_limit(guest_id)
        if retry_after is not None:
            raise GuestError(
                429,
                words.GUEST_RATE_LIMITED,
                headers={"Retry-After": str(retry_after)},
            )
        await self.prepare_nets(session)
        scrubbed_text = self.scrub_text(session.id, cleaned)
        await self.ensure_schema()
        sid = secrets.token_hex(12)
        now = utc_now()

        async def _op() -> dict[str, Any] | None:
            async with self._db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._db._configure_conn(conn)
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        """
                        SELECT label FROM guest_links
                        WHERE id = ? AND session_id = ? AND revoked_at IS NULL AND expires_at > ?
                        """,
                        (guest_id, session.id, now),
                    ) as cur:
                        link_row = await cur.fetchone()
                    if link_row is None:
                        await conn.execute("ROLLBACK")
                        return None
                    label = str(link_row["label"])
                    await conn.execute(
                        """
                        INSERT INTO guest_suggestions (
                            id, guest_id, session_id, label, text, status, created_at, resolved_at
                        ) VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL)
                        """,
                        (sid, guest_id, session.id, label, scrubbed_text, now),
                    )
                    async with conn.execute(
                        "SELECT * FROM guest_suggestions WHERE id = ?", (sid,)
                    ) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    assert row is not None
                    return self._row_to_suggestion(row)
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        suggestion = await self._db._run_write(_op)
        if suggestion is None:
            self._drop_cached(guest_id)
            raise GuestError(403, words.GUEST_NO_ACCESS)
        await self._agent.broadcaster.broadcast(
            session.id, {"type": "guest_suggestion_created", "suggestion": suggestion}
        )
        return suggestion

    def _is_session_busy(self, session_id: str) -> bool:
        if self._agent.is_running(session_id):
            return True
        runtimes = getattr(self._agent, "_runtimes", None)
        rt = runtimes.get(session_id) if isinstance(runtimes, dict) else None
        return rt is not None and getattr(rt, "stopping_run_id", None) is not None

    async def _revert_suggestion(self, session_id: str, suggestion_id: str) -> None:
        async def _op() -> None:
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                await conn.execute(
                    """
                    UPDATE guest_suggestions
                    SET status = 'pending', resolved_at = NULL
                    WHERE id = ? AND session_id = ? AND status = 'accepted'
                    """,
                    (suggestion_id, session_id),
                )
                await conn.commit()

        await self._db._run_write(_op)

    async def _revert_shielded(self, session_id: str, suggestion_id: str) -> None:
        async def _run() -> None:
            with suppress(Exception):
                await self._revert_suggestion(session_id, suggestion_id)

        task = asyncio.create_task(_run())
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            with suppress(asyncio.CancelledError):
                await task
            raise

    async def review_suggestion(
        self,
        *,
        session_id: str,
        suggestion_id: str,
        action: Literal["accept", "dismiss"],
    ) -> dict[str, Any]:
        session = await self._db.get_session(session_id)
        if session is None:
            raise GuestError(404, "Session not found")
        if action == "accept" and session.agent_id == "phone":
            raise GuestError(409, words.PHONE_SESSION_READ_ONLY)
        if action == "accept" and self._is_session_busy(session_id):
            raise GuestError(409, words.GUEST_SESSION_BUSY)
        target_status = "accepted" if action == "accept" else "dismissed"
        now = utc_now()

        async def _op() -> tuple[str, dict[str, Any] | None]:
            async with self._db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self._db._configure_conn(conn)
                if not await _table_exists(conn, "guest_suggestions"):
                    return "not_found", None
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT agent_id FROM sessions WHERE id = ? AND deleted_at IS NULL",
                        (session_id,),
                    ) as cur:
                        session_row = await cur.fetchone()
                    if session_row is None:
                        await conn.execute("ROLLBACK")
                        return "session_missing", None
                    if action == "accept" and str(session_row["agent_id"]) == "phone":
                        await conn.execute("ROLLBACK")
                        return "phone_read_only", None
                    if action == "accept" and self._is_session_busy(session_id):
                        await conn.execute("ROLLBACK")
                        return "busy", None
                    async with conn.execute(
                        "SELECT status FROM guest_suggestions WHERE id = ? AND session_id = ?",
                        (suggestion_id, session_id),
                    ) as cur:
                        existing = await cur.fetchone()
                    if existing is None:
                        await conn.execute("ROLLBACK")
                        return "not_found", None
                    if str(existing["status"]) != "pending":
                        await conn.execute("ROLLBACK")
                        return "resolved", None
                    await conn.execute(
                        """
                        UPDATE guest_suggestions
                        SET status = ?, resolved_at = ?
                        WHERE id = ? AND session_id = ? AND status = 'pending'
                        """,
                        (target_status, now, suggestion_id, session_id),
                    )
                    async with conn.execute(
                        "SELECT * FROM guest_suggestions WHERE id = ?", (suggestion_id,)
                    ) as cur:
                        row = await cur.fetchone()
                    await conn.execute("COMMIT")
                    assert row is not None
                    return "ok", self._row_to_suggestion(row)
                except Exception:
                    await conn.execute("ROLLBACK")
                    raise

        outcome, suggestion = await self._db._run_write(_op)
        if outcome == "session_missing":
            raise GuestError(404, "Session not found")
        if outcome == "phone_read_only":
            raise GuestError(409, words.PHONE_SESSION_READ_ONLY)
        if outcome == "not_found":
            raise GuestError(404, words.GUEST_SUGGESTION_NOT_FOUND)
        if outcome == "resolved":
            raise GuestError(409, words.GUEST_SUGGESTION_RESOLVED)
        if outcome == "busy":
            raise GuestError(409, words.GUEST_SESSION_BUSY)
        assert suggestion is not None
        if action == "accept":
            tracker: dict[str, Any] = {
                "session_id": session_id,
                "created": False,
                "refusal": None,
            }
            token = _ACCEPT_TRACKER.set(tracker)
            try:
                await self._agent.handle_user_message(session_id, suggestion["text"])
            except BaseException:
                if not tracker["created"]:
                    await self._revert_shielded(session_id, suggestion_id)
                raise
            finally:
                _ACCEPT_TRACKER.reset(token)
            if not tracker["created"]:
                await self._revert_shielded(session_id, suggestion_id)
                refusal = tracker["refusal"]
                if refusal is not None:
                    if refusal in _AGENT_REFUSAL_MESSAGES:
                        status = _AGENT_REFUSAL_MESSAGES[refusal]
                        detail = "Session not found" if status == 404 else words.GUEST_SESSION_BUSY
                        raise GuestError(status, detail)
                    raise GuestError(409, refusal)
                still_here = await self._db.get_session(session_id) is not None
                if still_here:
                    raise GuestError(409, words.GUEST_SESSION_BUSY)
                raise GuestError(404, "Session not found")
        await self._agent.broadcaster.broadcast(
            session_id, {"type": "guest_suggestion_updated", "suggestion": suggestion}
        )
        return suggestion

    # ------------------------------------------------------------ WS streams

    def connect_socket(
        self, guest_id: str, session_id: str, ws: WebSocket
    ) -> _GuestSocket:
        sub = _GuestSocket(guest_id, session_id, ws, self.disconnect_socket)
        self._sockets_by_guest.setdefault(guest_id, set()).add(sub)
        self._sockets_by_session.setdefault(session_id, set()).add(sub)
        return sub

    def disconnect_socket(self, sub: _GuestSocket) -> None:
        sub.stop()
        sub.delta_buffers.clear()
        by_guest = self._sockets_by_guest.get(sub.guest_id)
        if by_guest is not None:
            by_guest.discard(sub)
            if not by_guest:
                del self._sockets_by_guest[sub.guest_id]
        by_session = self._sockets_by_session.get(sub.session_id)
        if by_session is not None:
            by_session.discard(sub)
            if not by_session:
                del self._sockets_by_session[sub.session_id]

    def _schedule_close(self, ws: WebSocket, code: int) -> None:
        async def _close() -> None:
            with suppress(Exception):
                await asyncio.wait_for(ws.close(code=code), timeout=1.0)

        try:
            task = asyncio.get_running_loop().create_task(_close())
        except RuntimeError:
            return
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)

    async def _close_guest_sockets(self, guest_id: str) -> None:
        subs = list(self._sockets_by_guest.get(guest_id, ()))
        for sub in subs:
            self.disconnect_socket(sub)
            with suppress(Exception):
                await asyncio.wait_for(sub.ws.close(code=4403), timeout=1.0)

    def _flush_delta_key(
        self, session_id: str, sub: _GuestSocket, key: tuple[str, Any]
    ) -> dict[str, Any] | None:
        buffered = sub.delta_buffers.pop(key, "")
        if not buffered:
            return None
        return {
            "type": key[0],
            "message_id": key[1],
            "delta": self.scrub_text(session_id, buffered),
        }

    def _flush_deltas(
        self,
        session_id: str,
        sub: _GuestSocket,
        *,
        kind: str | None = None,
        message_id: Any = None,
        exclude_message_id: Any = None,
    ) -> list[dict[str, Any]]:
        flushed: list[dict[str, Any]] = []
        for key in list(sub.delta_buffers):
            if kind is not None and key[0] != kind:
                continue
            if message_id is not None and key[1] != message_id:
                continue
            if exclude_message_id is not None and key[1] == exclude_message_id:
                continue
            event = self._flush_delta_key(session_id, sub, key)
            if event is not None:
                flushed.append(event)
        return flushed

    def _events_for_guest(
        self, sub: _GuestSocket, session_id: str, event: dict[str, Any]
    ) -> list[dict[str, Any]]:
        kind = event.get("type")
        if kind not in _ALLOWED_GUEST_EVENTS:
            return []
        if kind in ("content_delta", "reasoning_delta"):
            delta = event.get("delta")
            if not isinstance(delta, str):
                return []
            mid = event.get("message_id")
            out = self._flush_deltas(session_id, sub, kind=kind, exclude_message_id=mid)
            key = (kind, mid)
            combined = sub.delta_buffers.pop(key, "") + delta
            # Hold the trailing non-whitespace word so split emails and tokens scrub whole.
            idx = max((combined.rfind(ch) for ch in (" ", "\n", "\t", "\r")), default=-1)
            if idx >= 0:
                emit, held = combined[: idx + 1], combined[idx + 1 :]
                if len(held) > _MAX_DELTA_BUFFER:
                    emit, held = combined, ""
            elif len(combined) > _MAX_DELTA_BUFFER:
                emit, held = combined, ""
            else:
                emit, held = "", combined
            if held:
                sub.delta_buffers[key] = held
            if emit:
                out.append(
                    {
                        "type": kind,
                        "message_id": mid,
                        "delta": self.scrub_text(session_id, emit),
                    }
                )
            return out
        if kind in ("message_created", "message_updated", "message_completed"):
            msg = event.get("message")
            if not isinstance(msg, (ChatMessage, dict)):
                return []
            mid = msg.id if isinstance(msg, ChatMessage) else msg.get("id")
            out: list[dict[str, Any]] = []
            if kind == "message_created":
                out.extend(self._flush_deltas(session_id, sub, exclude_message_id=mid))
            elif kind == "message_completed":
                out.extend(self._flush_deltas(session_id, sub, message_id=mid))
            out.append({"type": kind, "message": self.scrub_message(session_id, msg)})
            return out
        if kind == "status":
            raw_detail = event.get("detail")
            return [
                {
                    "type": "status",
                    "state": event.get("state"),
                    "detail": (
                        self.scrub_text(session_id, str(raw_detail))
                        if raw_detail is not None
                        else ""
                    ),
                }
            ]
        if kind == "work_updated":
            return [
                {
                    "type": "work_updated",
                    "work": self._scrub_work(session_id, event.get("work")),
                }
            ]
        if kind == "turn_completed":
            out = self._flush_deltas(session_id, sub)
            out.append({"type": "turn_completed"})
            return out
        if kind in ("guest_suggestion_created", "guest_suggestion_updated"):
            suggestion = event.get("suggestion")
            if not isinstance(suggestion, dict) or suggestion.get("guest_id") != sub.guest_id:
                return []
            return [
                {
                    "type": kind,
                    "suggestion": self._scrub_suggestion_dict(session_id, suggestion),
                }
            ]
        return []

    def hear(self, session_id: str, event: dict[str, Any]) -> None:
        """Track in-flight accept outcomes and fan out scrubbed events to guest sockets."""
        tracker = _ACCEPT_TRACKER.get()
        if tracker is not None and tracker["session_id"] == session_id:
            kind = event.get("type")
            if kind == "message_created":
                tracker["created"] = True
            elif kind == "error" and not tracker["created"] and tracker["refusal"] is None:
                message = event.get("message")
                tracker["refusal"] = str(message) if message else words.GUEST_SESSION_BUSY
        subs = list(self._sockets_by_session.get(session_id, ()))
        if not subs:
            return
        now_ts = time.time()
        for sub in subs:
            cached = self._by_id.get(sub.guest_id)
            if cached is None or now_ts >= cached.expires_ts:
                self._drop_cached(sub.guest_id)
                self.disconnect_socket(sub)
                self._schedule_close(sub.ws, 4403)
                continue
            for filtered in self._events_for_guest(sub, session_id, event):
                if not sub.enqueue(filtered):
                    self.disconnect_socket(sub)
                    self._schedule_close(sub.ws, 1013)
                    break

    async def close(self) -> None:
        for gid in list(self._sockets_by_guest):
            await self._close_guest_sockets(gid)
        for task in list(self._startup_revoke_tasks):
            task.cancel()
        if self._cleanup_tasks:
            await asyncio.gather(*list(self._cleanup_tasks), return_exceptions=True)


def _raise_http(exc: GuestError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail, headers=exc.headers)


def register_guest_routes(
    app: FastAPI, require_auth: Callable[..., Awaitable[None]]
) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    answer_guards = [Depends(require_auth), allow("answer")]
    all_guards = [Depends(require_auth), allow("all")]
    guest_guards = [allow("guest")]

    @app.get("/api/guests", dependencies=look_guards)
    async def list_guests(request: Request) -> dict[str, Any]:
        return {"links": await request.app.state.guests.list_links()}

    @app.post("/api/guests", dependencies=all_guards)
    async def create_guest(
        body: CreateGuestRequest, request: Request, response: Response
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        try:
            return await request.app.state.guests.create_link(
                session_id=body.session_id,
                ttl=body.ttl,
                label=body.label,
            )
        except GuestError as exc:
            _raise_http(exc)

    @app.get("/api/guests/view", dependencies=guest_guards)
    async def guest_view(request: Request, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        guest_id = request.scope.get("guest")
        if not isinstance(guest_id, str) or not guest_id:
            raise HTTPException(status_code=403, detail=words.GUEST_NO_ACCESS)
        try:
            return await request.app.state.guests.get_guest_view(guest_id)
        except GuestError as exc:
            _raise_http(exc)

    @app.get("/api/guests/changes", dependencies=guest_guards)
    async def guest_changes(request: Request, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        guest_id = request.scope.get("guest")
        if not isinstance(guest_id, str) or not guest_id:
            raise HTTPException(status_code=403, detail=words.GUEST_NO_ACCESS)
        try:
            return await request.app.state.guests.get_guest_changes(guest_id)
        except GuestError as exc:
            _raise_http(exc)

    @app.post("/api/guests/suggest", dependencies=guest_guards)
    async def guest_suggest(
        body: GuestSuggestionRequest, request: Request
    ) -> dict[str, Any]:
        guest_id = request.scope.get("guest")
        if not isinstance(guest_id, str) or not guest_id:
            raise HTTPException(status_code=403, detail=words.GUEST_NO_ACCESS)
        try:
            suggestion = await request.app.state.guests.create_suggestion(
                guest_id, body.text
            )
        except GuestError as exc:
            _raise_http(exc)
        return {"suggestion": suggestion}

    @app.delete("/api/guests/{guest_id}", dependencies=all_guards)
    async def revoke_guest(guest_id: str, request: Request) -> dict[str, Any]:
        revoked = await request.app.state.guests.revoke_link(guest_id)
        if revoked is None:
            raise HTTPException(status_code=404, detail=words.GUEST_LINK_NOT_FOUND)
        return revoked

    @app.post(
        "/api/sessions/{session_id}/suggestions/{sid}",
        dependencies=[*answer_guards, Depends(writable_session)],
    )
    async def review_guest_suggestion(
        session_id: str,
        sid: str,
        body: ReviewSuggestionRequest,
        request: Request,
    ) -> dict[str, Any]:
        if body.action == "accept":
            require_rights(request, "all")
        try:
            suggestion = await request.app.state.guests.review_suggestion(
                session_id=session_id,
                suggestion_id=sid,
                action=body.action,
            )
        except GuestError as exc:
            _raise_http(exc)
        return {"suggestion": suggestion}

    @app.websocket("/ws/guest", dependencies=guest_guards)
    async def guest_websocket(websocket: WebSocket) -> None:
        guests: Guests = websocket.app.state.guests
        guest_id = websocket.scope.get("guest")
        if not isinstance(guest_id, str) or not guest_id:
            await websocket.close(code=4403)
            return
        guest = await guests.get_active_guest(guest_id)
        if guest is None:
            await websocket.close(code=4403)
            return
        session = await websocket.app.state.db.get_session(guest["session_id"])
        if session is None:
            await websocket.close(code=4404)
            return
        await guests.prepare_nets(session)
        # Re-check after awaiting so a link revoked mid-connect never accepts a socket.
        if await guests.get_active_guest(guest_id) is None:
            await websocket.close(code=4403)
            return
        await websocket.accept()
        sub = guests.connect_socket(guest_id, session.id, websocket)
        try:
            while True:
                payload = await websocket.receive_json()
                if await guests.get_active_guest(guest_id) is None:
                    await websocket.close(code=4403)
                    return
                if isinstance(payload, dict) and payload.get("type") == "ping":
                    ok = sub.enqueue({"type": "pong"})
                else:
                    ok = sub.enqueue({"type": "error", "message": words.GUEST_NO_ACCESS})
                if not ok:
                    guests.disconnect_socket(sub)
                    with suppress(Exception):
                        await asyncio.wait_for(websocket.close(code=1013), timeout=1.0)
                    return
        except (WebSocketDisconnect, WebSocketDisconnected, asyncio.CancelledError, ValueError):
            pass
        finally:
            guests.disconnect_socket(sub)
