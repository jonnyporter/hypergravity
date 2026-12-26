"""Per-project active Preview sign-in origin tracking.

Only exact origins are validated and persisted in SQLite. Cookie values and
browser cookie imports are never accepted or stored.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import re
from collections.abc import Collection
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..db import Database, utc_now

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS preview_sign_ins (
    project TEXT NOT NULL,
    origin TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project, origin)
);
"""

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class InvalidSignInError(ValueError):
    """Raised when a sign-in update fails validation."""


class InvalidOriginError(InvalidSignInError):
    """Raised when an origin is not an exact https:// or allowed loopback origin."""


class SignInUpdate(BaseModel):
    """Payload for `POST /api/preview/sign-in`. Extra fields such as `browser` or `cookies` are rejected."""

    model_config = ConfigDict(extra="forbid")

    project: str = Field(min_length=1, max_length=4096)
    session_id: str | None = Field(default=None, max_length=200)
    origin: str = Field(min_length=1, max_length=2048)
    active: StrictBool


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _normalize_project(project: str) -> str:
    if not isinstance(project, str) or _has_control_chars(project):
        raise InvalidSignInError("Invalid project path.")
    cleaned = project.strip()
    if not cleaned or not os.path.isabs(cleaned):
        raise InvalidSignInError("Project path must be absolute.")
    return os.path.realpath(cleaned)


def _parse_port_str(port_str: str) -> int:
    if not port_str or not port_str.isascii() or not port_str.isdigit() or port_str.startswith("0"):
        raise InvalidOriginError("Origin port must be a number between 1 and 65535.")
    port = int(port_str)
    if not (1 <= port <= 65535):
        raise InvalidOriginError("Origin port must be a number between 1 and 65535.")
    return port


def _canonical_host(netloc: str) -> tuple[str, str, int | None]:
    if not netloc:
        raise InvalidOriginError("Origin must include a host.")
    port: int | None = None
    if netloc.startswith("["):
        close = netloc.find("]")
        if close == -1:
            raise InvalidOriginError("Origin contains an invalid IPv6 host.")
        raw_host = netloc[1:close]
        rest = netloc[close + 1:]
        if "%" in raw_host:
            raise InvalidOriginError("Origin can’t include an IPv6 zone identifier.")
        if rest:
            if not rest.startswith(":"):
                raise InvalidOriginError("Origin contains an invalid host.")
            port = _parse_port_str(rest[1:])
        try:
            addr = ipaddress.IPv6Address(raw_host)
        except ValueError as exc:
            raise InvalidOriginError("Origin contains an invalid IPv6 host.") from exc
        canonical = addr.compressed
        return canonical, f"[{canonical}]", port

    if "[" in netloc or "]" in netloc:
        raise InvalidOriginError("Origin contains an invalid host.")
    if ":" in netloc:
        raw_host, port_str = netloc.split(":", 1)
        port = _parse_port_str(port_str)
    else:
        raw_host = netloc
    lower_host = raw_host.lower()
    if not lower_host:
        raise InvalidOriginError("Origin must include a host.")
    if not lower_host.isascii():
        raise InvalidOriginError("Origin host must use ASCII characters.")

    try:
        ipv4 = ipaddress.IPv4Address(lower_host)
    except ValueError:
        ipv4 = None
    if ipv4 is not None:
        canonical = str(ipv4)
        return canonical, canonical, port

    if len(lower_host) > 253 or lower_host.startswith(".") or lower_host.endswith("."):
        raise InvalidOriginError("Origin contains an invalid host.")
    labels = lower_host.split(".")
    if any(not _LABEL_RE.fullmatch(label) for label in labels) or all(label.isdigit() for label in labels):
        raise InvalidOriginError("Origin contains an invalid host.")
    return lower_host, lower_host, port


def normalize_origin(
    raw: str,
    *,
    project_ports: Collection[int] | None = None,
) -> str:
    """Validate and canonicalize an exact `https://` or loopback origin."""
    if not isinstance(raw, str) or _has_control_chars(raw):
        raise InvalidOriginError("Enter a valid exact origin.")
    stripped = raw.strip()
    if not stripped or any(ch.isspace() for ch in stripped) or "\\" in stripped:
        raise InvalidOriginError("Enter a valid exact origin.")
    if "*" in stripped:
        raise InvalidOriginError("Origin can’t include wildcards.")
    if "?" in stripped or "#" in stripped:
        raise InvalidOriginError("Origin can’t include a query or fragment.")
    try:
        parsed = urlsplit(stripped)
    except ValueError as exc:
        raise InvalidOriginError("Enter a valid exact origin.") from exc

    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise InvalidOriginError("Origin must use https:// or a project loopback http:// address.")
    if not stripped.lower().startswith(f"{scheme}://"):
        raise InvalidOriginError("Enter a valid exact origin.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise InvalidOriginError("Origin can’t include credentials.")
    if parsed.path not in ("", "/"):
        raise InvalidOriginError("Origin can’t include a path.")

    canonical_host, host_part, port = _canonical_host(parsed.netloc)
    default_port = 443 if scheme == "https" else 80
    effective_port = port if port is not None else default_port

    if scheme == "http" and canonical_host not in _LOOPBACK_HOSTS:
        raise InvalidOriginError("Origin must use https:// unless it’s a loopback address.")
    if canonical_host in _LOOPBACK_HOSTS and project_ports is not None:
        allowed_ports = {
            p for p in project_ports if isinstance(p, int) and not isinstance(p, bool)
        }
        if effective_port not in allowed_ports:
            raise InvalidOriginError("Loopback origin port isn’t running for this project.")

    if effective_port == default_port:
        return f"{scheme}://{host_part}"
    return f"{scheme}://{host_part}:{effective_port}"


class SignInStore:
    """Lazily persists per-project active Preview sign-in origins (never cookie values)."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._loaded = False
        self._load_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._origins: dict[str, set[str]] = {}

    async def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        async with self._load_lock:
            if self._loaded:
                return

            async def _create() -> None:
                async with self._db._connect() as conn:
                    await conn.executescript(SCHEMA_SQL)
                    await self._db._configure_conn(conn)
                    await conn.commit()

            await self._db._run_write(_create)
            loaded: dict[str, set[str]] = {}
            async with self._db._connect() as conn:
                await self._db._configure_conn(conn)
                async with conn.execute("SELECT project, origin FROM preview_sign_ins") as cur:
                    rows = await cur.fetchall()
            for raw_project, raw_origin in rows:
                try:
                    project = _normalize_project(str(raw_project))
                    origin = normalize_origin(str(raw_origin))
                except InvalidSignInError:
                    continue
                loaded.setdefault(project, set()).add(origin)
            self._origins = loaded
            self._loaded = True

    async def load(self) -> None:
        await self._ensure_loaded()

    async def set_active(
        self,
        project: str,
        origin: str,
        active: bool,
        *,
        project_ports: Collection[int] | None = None,
        session_id: str | None = None,
    ) -> list[str]:
        if not isinstance(active, bool):
            raise InvalidSignInError("Sign-in active state must be true or false.")
        if session_id is not None and (not isinstance(session_id, str) or _has_control_chars(session_id)):
            raise InvalidSignInError("Invalid session identifier.")
        norm_project = _normalize_project(project)
        # Always allow clearing a stored loopback origin even after its dev server stops.
        norm_origin = normalize_origin(origin, project_ports=project_ports if active else None)

        async with self._write_lock:
            await self._ensure_loaded()
            now = utc_now()
            committed = False

            async def _op() -> None:
                nonlocal committed
                async with self._db._connect() as conn:
                    await self._db._configure_conn(conn)
                    if active:
                        await conn.execute(
                            """
                            INSERT INTO preview_sign_ins (project, origin, updated_at)
                            VALUES (?, ?, ?)
                            ON CONFLICT(project, origin) DO UPDATE SET updated_at = excluded.updated_at
                            """,
                            (norm_project, norm_origin, now),
                        )
                    else:
                        await conn.execute(
                            "DELETE FROM preview_sign_ins WHERE project = ? AND origin = ?",
                            (norm_project, norm_origin),
                        )
                    await conn.commit()
                    committed = True

            try:
                await self._db._run_write(_op)
            finally:
                # Apply committed changes even if cancellation hits while closing the connection.
                if committed:
                    bucket = self._origins.setdefault(norm_project, set())
                    if active:
                        bucket.add(norm_origin)
                    else:
                        bucket.discard(norm_origin)
                        if not bucket:
                            self._origins.pop(norm_project, None)
            return sorted(self._origins.get(norm_project, ()))

    async def update(
        self,
        payload: SignInUpdate,
        *,
        project_ports: Collection[int] | None = None,
    ) -> list[str]:
        return await self.set_active(
            payload.project,
            payload.origin,
            payload.active,
            project_ports=project_ports,
            session_id=payload.session_id,
        )

    def _safe_project(self, project: str) -> str | None:
        try:
            return _normalize_project(project)
        except InvalidSignInError:
            return None

    async def origins(self, project: str) -> list[str]:
        await self._ensure_loaded()
        norm_project = self._safe_project(project)
        if norm_project is None:
            return []
        return sorted(self._origins.get(norm_project, ()))

    async def all_origins(self) -> dict[str, list[str]]:
        await self._ensure_loaded()
        return {project: sorted(origins) for project, origins in self._origins.items()}

    async def is_active(self, project: str, origin: str) -> bool:
        await self._ensure_loaded()
        norm_project = self._safe_project(project)
        if norm_project is None:
            return False
        try:
            norm_origin = normalize_origin(origin)
        except InvalidOriginError:
            return False
        return norm_origin in self._origins.get(norm_project, ())

    async def has_active(self, project: str) -> bool:
        await self._ensure_loaded()
        norm_project = self._safe_project(project)
        if norm_project is None:
            return False
        return bool(self._origins.get(norm_project))

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def cached_origins(self, project: str) -> list[str]:
        if not self._loaded:
            raise RuntimeError("Sign-in store hasn’t been loaded yet.")
        norm_project = self._safe_project(project)
        if norm_project is None:
            return []
        return sorted(self._origins.get(norm_project, ()))

    def has_cached_active(self, project: str) -> bool:
        if not self._loaded:
            return True
        norm_project = self._safe_project(project)
        if norm_project is None:
            return False
        return bool(self._origins.get(norm_project))
