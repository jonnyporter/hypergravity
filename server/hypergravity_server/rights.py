"""Caller rights, fail-closed route scope guards, and startup scope verification."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketException
from fastapi.requests import HTTPConnection
from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.routing import Route, WebSocketRoute

from . import words
from .callers import FROM_AN_AGENT
from .clients import is_this_mac

Scope = Literal["public", "guest", "look", "answer", "all", "mac_only"]
DeviceRights = Literal["look", "answer", "all"]
DeviceKind = Literal["phone", "mac"]

PUBLIC = "public"
GUEST = "guest"
LOOK = "look"
ANSWER = "answer"
ALL = "all"
MAC_ONLY = "mac_only"

VALID_SCOPES: frozenset[str] = frozenset({PUBLIC, GUEST, LOOK, ANSWER, ALL, MAC_ONLY})
VALID_DEVICE_RIGHTS: frozenset[str] = frozenset({LOOK, ANSWER, ALL})
VALID_DEVICE_KINDS: frozenset[str] = frozenset({"phone", "mac"})

DEFAULT_DEVICE_RIGHTS: DeviceRights = ALL
DEFAULT_DEVICE_KIND: DeviceKind = "phone"

RIGHTS_RANK: dict[str, int] = {
    LOOK: 1,
    ANSWER: 2,
    ALL: 3,
    MAC_ONLY: 4,
}

# Steps allowed on POST /api/sessions/{id}/do for callers with `answer` rights.
DO_ANSWER_STEPS: frozenset[str] = frozenset({"allow", "refuse", "stop"})
# Single-shot approval decisions allowed for callers with `answer` rights.
SINGLE_SHOT_APPROVAL_DECISIONS: frozenset[str] = frozenset({"approve", "reject"})

MAC_VERIFIED_SCOPE_KEY = "_hg_mac_verified"
ROUTE_SCOPE_ATTR = "_hg_route_scope"
_WS_MAX_REASON_BYTES = 123


def extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def token_matches(provided: str | None, expected: str) -> bool:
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


def _app_key(state: Any) -> str | None:
    """The one the app has made for this run and told nobody else. Not every app does."""
    key = getattr(state, "app_key", None)
    return key if isinstance(key, str) and key else None


def is_known_key(token: str | None, state: Any) -> bool:
    if (own := _app_key(state)) and token_matches(token, own):
        return True
    saved = getattr(getattr(state, "config", None), "token", None)
    if not isinstance(saved, str):
        return False
    # Where the app has a key of its own, the saved one alone says nothing. It has to be seen who calls.
    return (own is None or getattr(state, "callers", None) is not None) and token_matches(token, saved)


async def problem_with_peer(connection: HTTPConnection, token: str | None) -> str | None:
    """Why the program that calls is sent away, though it knows a key."""
    state = connection.scope["app"].state
    callers = getattr(state, "callers", None)
    if callers is None:
        return None
    host, port = connection.client or ("", 0)
    if (own := _app_key(state)) is None or not token_matches(token, own):
        return await callers.problem(host, port)
    if await asyncio.to_thread(callers.is_app, host, port) is True:
        return None
    # Whoever else has the key of the app has taken it from there.
    return await callers.problem(host, port) or FROM_AN_AGENT


def caller_rights(connection: HTTPConnection) -> str | None:
    """Return rights for the caller: None for guests or unverified callers, device rights
    for paired remote devices, or 'mac_only' for verified loopback callers."""
    scope = connection.scope
    if "guest" in scope:
        return None
    if "phone" in scope:
        app = scope.get("app")
        state = getattr(app, "state", None)
        devices = getattr(state, "devices", None)
        rights = devices.rights_of(scope["phone"]) if devices is not None else scope.get("rights")
        return rights if isinstance(rights, str) and rights in VALID_DEVICE_RIGHTS else None
    host = connection.client.host if connection.client else None
    if not is_this_mac(host):
        return None
    app = scope.get("app")
    state = getattr(app, "state", None)
    if not is_known_key(extract_bearer(connection.headers.get("authorization")), state):
        return None
    # When Callers is enabled on the app, require_auth must have verified the peer process.
    if getattr(state, "callers", None) is not None and not scope.get(MAC_VERIFIED_SCOPE_KEY, False):
        return None
    return MAC_ONLY


def has_rights(rights: str | None, needed: str) -> bool:
    if needed == PUBLIC:
        return True
    if rights is None or needed not in RIGHTS_RANK:
        return False
    return RIGHTS_RANK.get(rights, 0) >= RIGHTS_RANK[needed]


def _detail_for_scope(scope: str) -> str:
    if scope == MAC_ONLY:
        return words.MAC_ONLY
    if scope == GUEST:
        return words.GUEST_NO_ACCESS
    return words.INSUFFICIENT_RIGHTS


def _ws_reason(text: str) -> str:
    return text.encode("utf-8")[:_WS_MAX_REASON_BYTES].decode("utf-8", errors="ignore")


def require_rights(connection: HTTPConnection, needed: str) -> None:
    """Raise 403 when the caller lacks `needed` rights."""
    if not has_rights(caller_rights(connection), needed):
        raise HTTPException(status_code=403, detail=_detail_for_scope(needed))


async def _verify_ws_loopback(websocket: WebSocket) -> None:
    scope = websocket.scope
    if "guest" in scope or "phone" in scope or scope.get(MAC_VERIFIED_SCOPE_KEY):
        return
    app = scope.get("app")
    state = getattr(app, "state", None)
    token = extract_bearer(websocket.headers.get("authorization"))
    if not is_known_key(token, state):
        raise WebSocketException(code=4401, reason="Unauthorized")
    host = websocket.client.host if websocket.client else None
    if not is_this_mac(host):
        raise WebSocketException(code=4403, reason=_ws_reason(words.MAC_ONLY))
    if problem := await problem_with_peer(websocket, token):
        raise WebSocketException(code=4403, reason=_ws_reason(problem))
    scope[MAC_VERIFIED_SCOPE_KEY] = True


def is_widget_update(connection: HTTPConnection) -> bool:
    return (connection.scope.get("method") == "PUT"
            and getattr(connection.scope.get("route"), "path", None) == "/api/widgets/{slot}")


def allow(scope: str) -> Any:
    """FastAPI dependency that declares and enforces a route's required scope."""
    if scope not in VALID_SCOPES:
        raise ValueError(f"Unknown route scope: {scope!r}")

    async def _check_scope(connection: HTTPConnection) -> None:
        if scope == "all" and connection.scope.get("widget_session") and is_widget_update(connection):
            return
        if scope == PUBLIC:
            return
        is_ws = isinstance(connection, WebSocket)
        if scope == GUEST:
            if "guest" in connection.scope:
                return
            if is_ws:
                raise WebSocketException(code=4403, reason=_ws_reason(words.GUEST_NO_ACCESS))
            raise HTTPException(status_code=403, detail=words.GUEST_NO_ACCESS)
        if is_ws:
            if "guest" in connection.scope:
                raise WebSocketException(code=4403, reason=_ws_reason(words.GUEST_NO_ACCESS))
            await _verify_ws_loopback(connection)
            if not has_rights(caller_rights(connection), scope):
                raise WebSocketException(code=4403, reason=_ws_reason(_detail_for_scope(scope)))
            return
        if not has_rights(caller_rights(connection), scope):
            raise HTTPException(status_code=403, detail=_detail_for_scope(scope))

        if isinstance(connection, Request) and connection.method in {"POST", "PATCH", "PUT", "DELETE"}:
            if sure := getattr(connection.app.state, "sure", None):
                await sure.guard(connection)

    setattr(_check_scope, ROUTE_SCOPE_ATTR, scope)
    return Depends(_check_scope)


def _scopes_in_dependant(dependant: Any) -> list[str]:
    found: list[str] = []
    if dependant is None:
        return found
    for dep in getattr(dependant, "dependencies", ()):
        call = getattr(dep, "call", None)
        marked = getattr(call, ROUTE_SCOPE_ATTR, None)
        if marked is not None:
            found.append(marked)
        found.extend(_scopes_in_dependant(dep))
    return found


def route_scopes(route: Any) -> list[str]:
    """Return all `allow(scope)` markers attached to a FastAPI route."""
    return _scopes_in_dependant(getattr(route, "dependant", None))


def _route_labels(route: Any) -> list[str]:
    if isinstance(route, (APIRoute, Route)) and route.methods:
        return [f"{method} {route.path}" for method in sorted(route.methods)]
    if isinstance(route, (APIWebSocketRoute, WebSocketRoute)):
        return [f"WS {route.path}"]
    path = getattr(route, "path", None)
    return [f"{type(route).__name__} {path}" if path is not None else repr(route)]


def verify_route_scopes(app: FastAPI) -> None:
    """Raise RuntimeError if any HTTP or WebSocket route lacks a valid, unambiguous allow(scope)."""
    problems: list[str] = []
    for route in app.routes:
        if not isinstance(route, (APIRoute, APIWebSocketRoute)):
            problems.extend(_route_labels(route))
            continue
        scopes = route_scopes(route)
        valid = [s for s in scopes if isinstance(s, str) and s in VALID_SCOPES]
        if not valid:
            problems.extend(_route_labels(route))
        elif len(valid) != len(scopes):
            problems.extend(f"{label} (invalid scope)" for label in _route_labels(route))
        elif len(set(valid)) > 1:
            problems.extend(f"{label} (conflicting scopes)" for label in _route_labels(route))
    if problems:
        raise RuntimeError(
            "Routes missing valid allow(scope) declaration: " + ", ".join(sorted(problems))
        )

async def writable_session(session_id: str, connection: HTTPConnection) -> AsyncIterator[None]:
    """Serialize writes after authentication and rights checks, before reading session data."""
    state = connection.app.state
    check = getattr(getattr(state, "work", None), "move_lock_reason", None)
    if check is None or not hasattr(state, "steps"):
        yield
        return
    if reason := check(session_id):
        raise HTTPException(status_code=409, detail=reason)
    async with state.steps.lock_for(session_id):
        if reason := check(session_id):
            raise HTTPException(status_code=409, detail=reason)
        yield
