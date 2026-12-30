"""PKCE OAuth flow for remote MCP servers (RFC 9728, RFC 8414, DCR, refresh rotation)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import os
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from .agents.process import run
from .agents.programs import opener
from .agents.setup import LONGEST_SECONDS
from .mcp_client import (
    INIT_LIST_TIMEOUT_SECONDS,
    MAX_HTTP_BODY_BYTES,
    McpAuthError,
    McpError,
    McpSsrfError,
    Resolver,
    Scrubber,
    fetch_checked_json,
    make_http_client,
    sanitize_error,
    url_origin,
    validate_outbound_url,
)

CALLBACK_PATH = "/callback"
OAUTH_TIMEOUT_SECONDS = LONGEST_SECONDS
TOKEN_EXPIRY_SKEW_SECONDS = 30.0
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
_MAX_CALLBACK_HEADER_BYTES = 16 * 1024
_PARAM_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:"([^"]*)"|([^\s,]+))')

OpenUrl = Callable[[str], Awaitable[bool]]


@dataclass(frozen=True)
class OAuthTokens:
    access_token: str = field(repr=False)
    token_type: str = "Bearer"
    refresh_token: str | None = field(default=None, repr=False)
    expires_at: float | None = None
    scope: str | None = None
    client_id: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    authorization_server: str | None = None
    token_endpoint: str | None = None
    resource: str | None = None

    def is_expired(self, now: float | None = None, skew: float = TOKEN_EXPIRY_SKEW_SECONDS) -> bool:
        if self.expires_at is None:
            return False
        at = time.time() if now is None else now
        return at >= self.expires_at - skew

    def to_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "token_type": self.token_type,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "scope": self.scope,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "authorization_server": self.authorization_server,
            "token_endpoint": self.token_endpoint,
            "resource": self.resource,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OAuthTokens:
        token = data.get("access_token")
        if not isinstance(token, str) or not token:
            raise ValueError("Missing access_token")
        expires = data.get("expires_at")
        return cls(
            access_token=token,
            token_type=str(data.get("token_type") or "Bearer"),
            refresh_token=data.get("refresh_token") if isinstance(data.get("refresh_token"), str) else None,
            expires_at=float(expires) if isinstance(expires, (int, float)) else None,
            scope=data.get("scope") if isinstance(data.get("scope"), str) else None,
            client_id=data.get("client_id") if isinstance(data.get("client_id"), str) else None,
            client_secret=data.get("client_secret") if isinstance(data.get("client_secret"), str) else None,
            authorization_server=(
                data.get("authorization_server") if isinstance(data.get("authorization_server"), str) else None
            ),
            token_endpoint=data.get("token_endpoint") if isinstance(data.get("token_endpoint"), str) else None,
            resource=data.get("resource") if isinstance(data.get("resource"), str) else None,
        )


@dataclass(frozen=True)
class OAuthMetadata:
    resource: str
    authorization_server: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None = None
    scopes_supported: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class OAuthSignInState:
    state: Literal["starting", "waiting", "failed", "ready"]
    link: str | None = None
    line: str = ""


class OAuthTokenStore(Protocol):
    def load(self, server_id: str) -> OAuthTokens | None: ...
    def save(self, server_id: str, tokens: OAuthTokens) -> None: ...
    def delete(self, server_id: str) -> None: ...


class _PendingFlow:
    def __init__(
        self,
        *,
        server: asyncio.Server,
        port: int,
        redirect_uri: str,
        state: str,
        code_verifier: str,
        metadata: OAuthMetadata,
        client_id: str,
        client_secret: str | None,
        allow_loopback: bool,
        code_future: asyncio.Future[str],
    ) -> None:
        self.server = server
        self.port = port
        self.redirect_uri = redirect_uri
        self.state = state
        self.code_verifier = code_verifier
        self.metadata = metadata
        self.client_id = client_id
        self.client_secret = client_secret
        self.allow_loopback = allow_loopback
        self.code_future = code_future
        self.consumed = False
        self.task: asyncio.Task[None] | None = None

    def clear_secrets(self) -> None:
        self.code_verifier = ""
        self.client_secret = None


def generate_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def parse_www_authenticate(header: str | None) -> dict[str, str]:
    if not header:
        return {}
    stripped = header.strip()
    if stripped.lower().startswith("bearer "):
        stripped = stripped[7:]
    found: dict[str, str] = {}
    for match in _PARAM_RE.finditer(stripped):
        key = match.group(1).lower()
        value = match.group(2) if match.group(2) is not None else match.group(3)
        found[key] = value
    return found


def _host_and_port(header: str) -> tuple[str, str | None]:
    value = header.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            return value, None
        rest = value[end + 1 :]
        return value[: end + 1], (rest[1:] if rest.startswith(":") else None)
    host, sep, port = value.partition(":")
    return host, (port if sep else None)


def _well_known_candidates(base_url: str, suffix: str) -> list[str]:
    parts = urlsplit(base_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    path = parts.path.rstrip("/")
    if path:
        return [f"{origin}/.well-known/{suffix}{path}", f"{origin}/.well-known/{suffix}"]
    return [f"{origin}/.well-known/{suffix}"]


def _host_matches(host: str, expected_host: str) -> bool:
    h = host.lower().rstrip(".")
    expected = expected_host.lower().rstrip(".")
    if h == expected:
        return True
    try:
        ipaddress.ip_address(expected)
        return False
    except ValueError:
        return h.endswith(f".{expected}")


async def validate_authorization_url(
    url: str,
    expected_host: str,
    *,
    allow_loopback: bool = False,
    resolver: Resolver | None = None,
) -> str:
    checked = await validate_outbound_url(
        url,
        allow_loopback=allow_loopback,
        require_https=True,
        resolver=resolver,
    )
    if not _host_matches(checked.host, expected_host):
        raise McpError("Sign-in page doesn’t match the authorization server.")  # words: draft
    return checked.url


async def discover_oauth_metadata(
    client: httpx.AsyncClient,
    server_url: str,
    *,
    www_authenticate: str | None = None,
    allow_loopback: bool = False,
    resolver: Resolver | None = None,
    pin_dns: bool = True,
    scrubber: Scrubber | None = None,
) -> OAuthMetadata:
    challenge = parse_www_authenticate(www_authenticate)
    resource_candidates: list[str] = []
    if hinted := challenge.get("resource_metadata"):
        resource_candidates.append(hinted)
    resource_candidates.extend(_well_known_candidates(server_url, "oauth-protected-resource"))

    server_origin = url_origin(server_url)
    protected: dict[str, Any] | None = None
    protected_from_hint = False
    for candidate in dict.fromkeys(resource_candidates):
        status, data, _ = await fetch_checked_json(
            client,
            "GET",
            candidate,
            headers={"Accept": "application/json", "User-Agent": "Hypergravity/2.0"},
            timeout=INIT_LIST_TIMEOUT_SECONDS,
            max_bytes=MAX_HTTP_BODY_BYTES,
            allow_loopback=allow_loopback,
            require_https=True,
            resolver=resolver,
            pin_dns=pin_dns,
            scrubber=scrubber,
        )
        if status == 200 and data:
            protected = data
            protected_from_hint = candidate == hinted and url_origin(candidate) != server_origin
            break
    if protected is None:
        raise McpError("This MCP server doesn’t provide OAuth sign-in details.")  # words: draft

    raw_resource = protected.get("resource")
    if isinstance(raw_resource, str) and raw_resource:
        if url_origin(raw_resource) != server_origin:
            raise McpError("OAuth resource metadata doesn’t match this MCP server.")  # words: draft
        resource = raw_resource
    elif protected_from_hint:
        raise McpError("OAuth resource metadata is missing its resource address.")  # words: draft
    else:
        resource = server_url

    servers = protected.get("authorization_servers")
    if not isinstance(servers, list) or not servers or not isinstance(servers[0], str):
        raise McpError("This MCP server didn’t list an authorization server.")  # words: draft
    checked_issuer = await validate_outbound_url(
        servers[0],
        allow_loopback=allow_loopback,
        require_https=True,
        resolver=resolver,
    )
    issuer_url = checked_issuer.url.rstrip("/")
    issuer_allow_loopback = allow_loopback and checked_issuer.is_loopback

    auth_meta: dict[str, Any] | None = None
    for candidate in _well_known_candidates(issuer_url, "oauth-authorization-server"):
        status, data, _ = await fetch_checked_json(
            client,
            "GET",
            candidate,
            headers={"Accept": "application/json", "User-Agent": "Hypergravity/2.0"},
            timeout=INIT_LIST_TIMEOUT_SECONDS,
            max_bytes=MAX_HTTP_BODY_BYTES,
            allow_loopback=issuer_allow_loopback,
            require_https=True,
            resolver=resolver,
            pin_dns=pin_dns,
            scrubber=scrubber,
        )
        if status == 200 and data:
            auth_meta = data
            break
    if auth_meta is None:
        raise McpError("Couldn’t read authorization server metadata.")  # words: draft

    reported_issuer = auth_meta.get("issuer")
    if isinstance(reported_issuer, str) and reported_issuer.rstrip("/") != issuer_url:
        raise McpError("Authorization server issuer didn’t match.")  # words: draft

    methods = auth_meta.get("code_challenge_methods_supported")
    if isinstance(methods, list) and methods and "S256" not in methods:
        raise McpError("The authorization server doesn’t support PKCE S256 sign-in.")  # words: draft

    auth_endpoint = auth_meta.get("authorization_endpoint")
    token_endpoint = auth_meta.get("token_endpoint")
    if not isinstance(auth_endpoint, str) or not isinstance(token_endpoint, str):
        raise McpError("Authorization server metadata is incomplete.")  # words: draft

    checked_auth = await validate_authorization_url(
        auth_endpoint,
        checked_issuer.host,
        allow_loopback=issuer_allow_loopback,
        resolver=resolver,
    )
    checked_token = (
        await validate_outbound_url(
            token_endpoint,
            allow_loopback=issuer_allow_loopback,
            require_https=True,
            resolver=resolver,
        )
    ).url

    raw_reg = auth_meta.get("registration_endpoint")
    reg_endpoint: str | None = None
    if isinstance(raw_reg, str) and raw_reg:
        reg_endpoint = (
            await validate_outbound_url(
                raw_reg,
                allow_loopback=issuer_allow_loopback,
                require_https=True,
                resolver=resolver,
            )
        ).url

    raw_scopes = protected.get("scopes_supported") or auth_meta.get("scopes_supported") or []
    scopes = [s for s in raw_scopes if isinstance(s, str) and s.strip()] if isinstance(raw_scopes, list) else []
    return OAuthMetadata(
        resource=resource,
        authorization_server=issuer_url,
        authorization_endpoint=checked_auth,
        token_endpoint=checked_token,
        registration_endpoint=reg_endpoint,
        scopes_supported=scopes,
    )


async def _default_open_url(url: str) -> bool:
    program = opener()
    if program is None:
        return False  # Elsewhere than on a Mac the app opens the page.
    try:
        code, _, _ = await run([program, url], dict(os.environ))
        return code == 0
    except OSError:
        return False


def _oauth_error_message(data: Mapping[str, Any], default: str, scrubber: Scrubber | None) -> str:
    raw = data.get("error_description") or data.get("error")
    if isinstance(raw, str) and raw.strip():
        return f"{default}: {sanitize_error(raw, scrubber)}."
    return default


def _build_tokens(
    data: Mapping[str, Any],
    *,
    now: float,
    previous: OAuthTokens | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
    metadata: OAuthMetadata | None = None,
) -> OAuthTokens:
    access_token = data.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise McpError("The authorization server didn’t return sign-in credentials.")  # words: draft
    raw_refresh = data.get("refresh_token")
    refresh_token = (
        raw_refresh
        if isinstance(raw_refresh, str) and raw_refresh
        else (previous.refresh_token if previous is not None else None)
    )
    expires_in = data.get("expires_in")
    expires_at = (
        now + float(expires_in)
        if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0
        else None
    )
    scope = data.get("scope")
    return OAuthTokens(
        access_token=access_token,
        token_type=str(data.get("token_type") or "Bearer"),
        refresh_token=refresh_token,
        expires_at=expires_at,
        scope=scope if isinstance(scope, str) else (previous.scope if previous is not None else None),
        client_id=client_id if client_id is not None else (previous.client_id if previous is not None else None),
        client_secret=(
            client_secret if client_secret is not None else (previous.client_secret if previous is not None else None)
        ),
        authorization_server=(
            metadata.authorization_server
            if metadata is not None
            else (previous.authorization_server if previous is not None else None)
        ),
        token_endpoint=(
            metadata.token_endpoint
            if metadata is not None
            else (previous.token_endpoint if previous is not None else None)
        ),
        resource=metadata.resource if metadata is not None else (previous.resource if previous is not None else None),
    )


async def _write_http_reply(
    writer: asyncio.StreamWriter,
    status: str,
    body: str,
    *,
    content_type: str = "text/plain; charset=utf-8",
) -> None:
    encoded = body.encode("utf-8")
    writer.write(
        (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(encoded)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        + encoded
    )
    await writer.drain()


class OAuthManager:
    """Serializes PKCE sign-in, callback handling, cancel, delete, and token refresh."""

    def __init__(
        self,
        store: OAuthTokenStore,
        *,
        open_url: OpenUrl | None = None,
        resolver: Resolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        scrubber: Scrubber | None = None,
        timeout_seconds: float = OAUTH_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store = store
        self._open_url = open_url or _default_open_url
        self._resolver = resolver
        self._pin_dns = transport is None
        self._scrub = scrubber
        self._timeout = timeout_seconds
        self._clock = clock
        self._client = make_http_client(timeout=INIT_LIST_TIMEOUT_SECONDS, transport=transport)
        self._lock = asyncio.Lock()
        self._pending: dict[str, _PendingFlow] = {}
        self._states: dict[str, OAuthSignInState] = {}

    def state_of(self, server_id: str) -> OAuthSignInState | None:
        return self._states.get(server_id)

    async def close(self) -> None:
        servers: list[asyncio.Server] = []
        async with self._lock:
            for server_id in list(self._pending):
                if (server := await self._cancel_locked(server_id)) is not None:
                    servers.append(server)
        for server in servers:
            await _wait_closed(server)
        await self._client.aclose()

    async def start(
        self,
        server_id: str,
        server_url: str,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        scope: str | None = None,
        www_authenticate: str | None = None,
        allow_loopback: bool = False,
    ) -> OAuthSignInState:
        failed_server: asyncio.Server | None = None
        try:
            async with self._lock:
                await self._cancel_locked(server_id)
                self._states[server_id] = OAuthSignInState(state="starting", line="Requesting sign-in details")  # words: draft
                try:
                    metadata = await discover_oauth_metadata(
                        self._client,
                        server_url,
                        www_authenticate=www_authenticate,
                        allow_loopback=allow_loopback,
                        resolver=self._resolver,
                        pin_dns=self._pin_dns,
                        scrubber=self._scrub,
                    )
                    issuer_allow_loopback = await self._issuer_allow_loopback(
                        metadata.authorization_server, allow_loopback=allow_loopback
                    )
                    holder: list[_PendingFlow] = []

                    async def _accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                        if not holder:
                            with suppress(asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, OSError, ConnectionError):
                                # Drain request headers before closing so macOS does not send RST over the 503 reply.
                                await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=1.0)
                            with suppress(OSError, ConnectionError):
                                await _write_http_reply(
                                    writer,
                                    "503 Service Unavailable",
                                    "Sign-in is still starting.",  # words: draft
                                )
                            writer.close()
                            with suppress(OSError, ConnectionError):
                                await writer.wait_closed()
                            return
                        await self._handle_callback(server_id, holder[0], reader, writer)

                    server = await asyncio.start_server(_accept, "127.0.0.1", 0)
                    port = server.sockets[0].getsockname()[1]
                    redirect_uri = f"http://127.0.0.1:{port}{CALLBACK_PATH}"
                    try:
                        resolved_client_id, resolved_secret = await self._resolve_client(
                            metadata,
                            redirect_uri,
                            client_id=client_id,
                            client_secret=client_secret,
                            allow_loopback=issuer_allow_loopback,
                        )
                    except BaseException:
                        server.close()
                        failed_server = server
                        raise
                    verifier, challenge = generate_pkce()
                    oauth_state = generate_state()
                    auth_params = {
                        "response_type": "code",
                        "client_id": resolved_client_id,
                        "redirect_uri": redirect_uri,
                        "state": oauth_state,
                        "code_challenge": challenge,
                        "code_challenge_method": "S256",
                        "resource": metadata.resource,
                    }
                    chosen_scope = scope or (" ".join(metadata.scopes_supported) if metadata.scopes_supported else "")
                    if chosen_scope:
                        auth_params["scope"] = chosen_scope
                    sep = "&" if "?" in metadata.authorization_endpoint else "?"
                    auth_url = f"{metadata.authorization_endpoint}{sep}{urlencode(auth_params)}"
                    expected_host = urlsplit(metadata.authorization_server).hostname or ""
                    try:
                        auth_url = await validate_authorization_url(
                            auth_url,
                            expected_host,
                            allow_loopback=issuer_allow_loopback,
                            resolver=self._resolver,
                        )
                    except BaseException:
                        server.close()
                        failed_server = server
                        raise
                    code_future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
                    flow = _PendingFlow(
                        server=server,
                        port=port,
                        redirect_uri=redirect_uri,
                        state=oauth_state,
                        code_verifier=verifier,
                        metadata=metadata,
                        client_id=resolved_client_id,
                        client_secret=resolved_secret,
                        allow_loopback=issuer_allow_loopback,
                        code_future=code_future,
                    )
                    holder.append(flow)
                    self._pending[server_id] = flow
                    try:
                        opened = await self._open_url(auth_url)
                        line = (
                            "Finish sign-in in your browser."  # words: draft
                            if opened
                            else "Open the sign-in page to continue."  # words: draft
                        )
                        view = OAuthSignInState(state="waiting", link=auth_url, line=line)
                        self._states[server_id] = view
                        flow.task = asyncio.create_task(self._await_flow(server_id, flow))
                        return view
                    except BaseException as exc:
                        self._pending.pop(server_id, None)
                        flow.clear_secrets()
                        flow.server.close()
                        failed_server = flow.server
                        if not flow.code_future.done():
                            flow.code_future.cancel()
                        if isinstance(exc, asyncio.CancelledError):
                            self._states.pop(server_id, None)
                        elif not isinstance(exc, McpError):
                            self._states[server_id] = OAuthSignInState(
                                state="failed",
                                line="Couldn’t open the sign-in page.",  # words: draft
                            )
                        raise
                except asyncio.CancelledError:
                    self._states.pop(server_id, None)
                    raise
                except McpSsrfError:
                    self._states[server_id] = OAuthSignInState(state="failed", line="Blocked an unsafe sign-in address.")  # words: draft
                    raise
                except McpError as exc:
                    self._states[server_id] = OAuthSignInState(state="failed", line=str(exc))
                    raise
        finally:
            if failed_server is not None:
                await _wait_closed(failed_server)

    async def wait(self, server_id: str) -> OAuthTokens | None:
        flow = self._pending.get(server_id)
        if flow is not None and flow.task is not None:
            await asyncio.gather(flow.task, return_exceptions=True)
        return await asyncio.to_thread(self._store.load, server_id)

    async def cancel(self, server_id: str) -> None:
        async with self._lock:
            server = await self._cancel_locked(server_id)
            self._states.pop(server_id, None)
        if server is not None:
            await _wait_closed(server)

    async def delete_server(self, server_id: str) -> None:
        async with self._lock:
            server = await self._cancel_locked(server_id)
            self._states.pop(server_id, None)
            await asyncio.to_thread(self._store.delete, server_id)
        if server is not None:
            await _wait_closed(server)

    async def get_access_token(
        self,
        server_id: str,
        *,
        allow_loopback: bool = False,
        force_refresh: bool = False,
    ) -> str | None:
        async with self._lock:
            tokens = await asyncio.to_thread(self._store.load, server_id)
            if tokens is None:
                return None
            if not force_refresh and not tokens.is_expired(now=self._clock()):
                return tokens.access_token
            if not tokens.refresh_token or not tokens.token_endpoint:
                self._states[server_id] = OAuthSignInState(state="failed", line="Sign-in needed.")  # words: draft
                return None
            refreshed = await self._refresh_locked(server_id, tokens, allow_loopback=allow_loopback)
            return refreshed.access_token

    async def refresh_after_unauthorized(self, server_id: str, *, allow_loopback: bool = False) -> bool:
        try:
            token = await self.get_access_token(server_id, allow_loopback=allow_loopback, force_refresh=True)
            return token is not None
        except McpError:
            return False

    async def _issuer_allow_loopback(self, issuer: str | None, *, allow_loopback: bool) -> bool:
        if not allow_loopback or not issuer:
            return False
        checked = await validate_outbound_url(
            issuer,
            allow_loopback=True,
            require_https=True,
            resolver=self._resolver,
        )
        return checked.is_loopback

    async def _resolve_client(
        self,
        metadata: OAuthMetadata,
        redirect_uri: str,
        *,
        client_id: str | None,
        client_secret: str | None,
        allow_loopback: bool,
    ) -> tuple[str, str | None]:
        if client_id and client_id.strip():
            return client_id.strip(), client_secret
        if not metadata.registration_endpoint:
            raise McpError("This MCP server requires a client ID to sign in.")  # words: draft
        payload = {
            "client_name": "Hypergravity",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }
        status, data, _ = await fetch_checked_json(
            self._client,
            "POST",
            metadata.registration_endpoint,
            headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "Hypergravity/2.0"},
            content=json.dumps(payload).encode("utf-8"),
            timeout=INIT_LIST_TIMEOUT_SECONDS,
            max_bytes=MAX_HTTP_BODY_BYTES,
            allow_loopback=allow_loopback,
            require_https=True,
            resolver=self._resolver,
            pin_dns=self._pin_dns,
            scrubber=self._scrub,
        )
        if status >= 400 or not isinstance(data.get("client_id"), str) or not data["client_id"]:
            raise McpError(_oauth_error_message(data, "Couldn’t register with the authorization server.", self._scrub))  # words: draft
        secret = data.get("client_secret")
        return data["client_id"], (secret if isinstance(secret, str) and secret else None)

    async def _cancel_locked(self, server_id: str) -> asyncio.Server | None:
        flow = self._pending.pop(server_id, None)
        if flow is None:
            return None
        flow.clear_secrets()
        if not flow.code_future.done():
            flow.code_future.cancel()
        # Close synchronously inside the lock; wait_closed() must run outside to avoid deadlocking callbacks.
        flow.server.close()
        if flow.task is not None and flow.task is not asyncio.current_task():
            flow.task.cancel()
            await asyncio.gather(flow.task, return_exceptions=True)
        return flow.server

    async def _handle_callback(
        self,
        server_id: str,
        flow: _PendingFlow,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            head_bytes = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
            if len(head_bytes) > _MAX_CALLBACK_HEADER_BYTES:
                await _write_http_reply(writer, "431 Request Header Fields Too Large", "Request too large.")
                return
            head = head_bytes.decode("latin-1")
            first, *lines = head.split("\r\n")
            parts = first.split(" ", 2)
            if len(parts) < 3:
                await _write_http_reply(writer, "400 Bad Request", "Invalid request.")
                return
            method, target, _ = parts
            headers = {
                name.strip().lower(): value.strip()
                for name, _, value in (line.partition(":") for line in lines if line)
            }
            if "origin" in headers:
                await _write_http_reply(writer, "403 Forbidden", "Forbidden.")
                return
            host_header = headers.get("host")
            if not host_header:
                await _write_http_reply(writer, "403 Forbidden", "Forbidden.")
                return
            host_name, host_port = _host_and_port(host_header)
            if host_name not in _LOCAL_HOSTS or (host_port is not None and host_port != str(flow.port)):
                await _write_http_reply(writer, "403 Forbidden", "Forbidden.")
                return
            if method != "GET":
                await _write_http_reply(writer, "405 Method Not Allowed", "Method not allowed.")
                return
            parsed = urlsplit(target)
            if parsed.path != CALLBACK_PATH:
                await _write_http_reply(writer, "404 Not Found", "Not found.")
                return
            query = parse_qs(parsed.query, keep_blank_values=True)
            got_state = (query.get("state") or [""])[0]
            if not secrets.compare_digest(got_state.encode("utf-8"), flow.state.encode("utf-8")):
                await _write_http_reply(writer, "400 Bad Request", "Sign-in state didn’t match.")  # words: draft
                return
            close_server = False
            async with self._lock:
                if self._pending.get(server_id) is not flow or flow.consumed or flow.code_future.done():
                    reply = ("410 Gone", "Sign-in already handled.", "text/plain; charset=utf-8")  # words: draft
                elif error := (query.get("error") or [""])[0]:
                    flow.consumed = True
                    close_server = True
                    desc = (query.get("error_description") or [""])[0]
                    reason = sanitize_error(desc or error, self._scrub)
                    flow.code_future.set_exception(McpError(f"Sign-in failed: {reason}."))  # words: draft
                    reply = (
                        "400 Bad Request",
                        "<html><body><p>Sign-in didn’t finish. You can close this tab.</p></body></html>",
                        "text/html; charset=utf-8",
                    )
                elif not (code := (query.get("code") or [""])[0]):
                    flow.consumed = True
                    close_server = True
                    flow.code_future.set_exception(McpError("Sign-in didn’t return a code."))  # words: draft
                    reply = (
                        "400 Bad Request",
                        "<html><body><p>Sign-in didn’t return a code. You can close this tab.</p></body></html>",
                        "text/html; charset=utf-8",
                    )
                else:
                    flow.consumed = True
                    close_server = True
                    flow.code_future.set_result(code)
                    reply = (
                        "200 OK",
                        "<html><body><p>Signed in. You can close this tab.</p></body></html>",
                        "text/html; charset=utf-8",
                    )
            status, body, content_type = reply
            await _write_http_reply(writer, status, body, content_type=content_type)
            if close_server:
                flow.server.close()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, ConnectionError, OSError):
            pass
        finally:
            writer.close()

    async def _await_flow(self, server_id: str, flow: _PendingFlow) -> None:
        try:
            code = await asyncio.wait_for(flow.code_future, timeout=self._timeout)
        except TimeoutError:
            async with self._lock:
                if self._pending.get(server_id) is flow:
                    self._pending.pop(server_id, None)
                    self._states[server_id] = OAuthSignInState(state="failed", line="Sign-in timed out. Try again.")  # words: draft
                flow.clear_secrets()
                flow.server.close()
            await _wait_closed(flow.server)
            return
        except asyncio.CancelledError:
            flow.clear_secrets()
            flow.server.close()
            return
        except McpError as exc:
            async with self._lock:
                if self._pending.get(server_id) is flow:
                    self._pending.pop(server_id, None)
                    self._states[server_id] = OAuthSignInState(state="failed", line=str(exc))
                flow.clear_secrets()
                flow.server.close()
            await _wait_closed(flow.server)
            return

        try:
            async with self._lock:
                try:
                    if self._pending.get(server_id) is not flow:
                        return
                    flow.server.close()
                    form = {
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": flow.redirect_uri,
                        "client_id": flow.client_id,
                        "code_verifier": flow.code_verifier,
                        "resource": flow.metadata.resource,
                    }
                    if flow.client_secret:
                        form["client_secret"] = flow.client_secret
                    status, data, _ = await fetch_checked_json(
                        self._client,
                        "POST",
                        flow.metadata.token_endpoint,
                        headers={
                            "Content-Type": "application/x-www-form-urlencoded",
                            "Accept": "application/json",
                            "User-Agent": "Hypergravity/2.0",
                        },
                        content=urlencode(form).encode("utf-8"),
                        timeout=INIT_LIST_TIMEOUT_SECONDS,
                        max_bytes=MAX_HTTP_BODY_BYTES,
                        allow_loopback=flow.allow_loopback,
                        require_https=True,
                        resolver=self._resolver,
                        pin_dns=self._pin_dns,
                        scrubber=self._scrub,
                    )
                    if status >= 400:
                        raise McpError(_oauth_error_message(data, "Couldn’t finish signing in.", self._scrub))  # words: draft
                    tokens = _build_tokens(
                        data,
                        now=self._clock(),
                        client_id=flow.client_id,
                        client_secret=flow.client_secret,
                        metadata=flow.metadata,
                    )
                    await asyncio.to_thread(self._store.save, server_id, tokens)
                    self._states[server_id] = OAuthSignInState(state="ready", line="Signed in")  # words: draft
                except McpError as exc:
                    self._states[server_id] = OAuthSignInState(state="failed", line=str(exc))
                finally:
                    flow.clear_secrets()
                    flow.server.close()
                    if self._pending.get(server_id) is flow:
                        self._pending.pop(server_id, None)
        finally:
            await _wait_closed(flow.server)

    async def _refresh_locked(
        self,
        server_id: str,
        tokens: OAuthTokens,
        *,
        allow_loopback: bool,
    ) -> OAuthTokens:
        assert tokens.refresh_token and tokens.token_endpoint
        form = {
            "grant_type": "refresh_token",
            "refresh_token": tokens.refresh_token,
        }
        if tokens.client_id:
            form["client_id"] = tokens.client_id
        if tokens.client_secret:
            form["client_secret"] = tokens.client_secret
        if tokens.resource:
            form["resource"] = tokens.resource
        issuer_allow_loopback = await self._issuer_allow_loopback(
            tokens.authorization_server, allow_loopback=allow_loopback
        )
        status, data, _ = await fetch_checked_json(
            self._client,
            "POST",
            tokens.token_endpoint,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "User-Agent": "Hypergravity/2.0",
            },
            content=urlencode(form).encode("utf-8"),
            timeout=INIT_LIST_TIMEOUT_SECONDS,
            max_bytes=MAX_HTTP_BODY_BYTES,
            allow_loopback=issuer_allow_loopback,
            require_https=True,
            resolver=self._resolver,
            pin_dns=self._pin_dns,
            scrubber=self._scrub,
        )
        if status >= 400:
            self._states[server_id] = OAuthSignInState(state="failed", line="Sign-in needed.")  # words: draft
            raise McpAuthError(_oauth_error_message(data, "Sign-in expired.", self._scrub), status_code=status)  # words: draft
        updated = _build_tokens(data, now=self._clock(), previous=tokens)
        await asyncio.to_thread(self._store.save, server_id, updated)
        return updated


def generate_state() -> str:
    return secrets.token_urlsafe(32)


async def _wait_closed(server: asyncio.Server) -> None:
    with suppress(OSError):
        await server.wait_closed()
