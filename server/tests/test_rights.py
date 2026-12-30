"""Caller rights, route scope registry, pairing bounds, device rights updates, and WS gating."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from hypergravity_server import devices as devices_module
from hypergravity_server import words
from hypergravity_server.agent import ResolveOutcome
from hypergravity_server.callers import FROM_AN_AGENT
from hypergravity_server.config import ServerConfig, decode_key, encode_key, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.devices import Devices, NotKnown, secret_id
from hypergravity_server.files import api as files_api
from hypergravity_server.files.api import may_see_keys
from hypergravity_server.main import create_app, dispatch_ws_client_event
from hypergravity_server.models import SessionSummary
from hypergravity_server.noise import public
from hypergravity_server.notifications import _OverflowItem
from hypergravity_server.rights import (
    MAC_VERIFIED_SCOPE_KEY,
    allow,
    caller_rights,
    is_known_key,
    problem_with_peer,
    route_scopes,
    verify_route_scopes,
)
from hypergravity_server.work_steps import StepRefused, StepRequest, WorkSteps
from tests.phone import DoorPhone, Keys, Left, Refused
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient

_TOKEN = "t" * 32

_EXPECTED_SCOPES: dict[str, str] = {
    "GET /api/screen/check": "all",
    "POST /api/screen/key": "all",
    "POST /api/screen/restore": "mac_only",
    "GET /api/screen/{device}": "mac_only",
    "PATCH /api/screen/{device}": "mac_only",
    "WS /ws/screen": "all",
    "GET /api/sessions/search": "look",
    "GET /api/workspaces/suggested": "look",
    "GET /api/workspaces/starters": "look",
    "GET /api/workers": "look",
    "GET /api/workers/runs": "look",
    "PATCH /api/workers/settings": "mac_only",
    "GET /api/tools": "look",
    "GET /api/tools/mcp-app": "look",
    "POST /api/tools/mcp-app/call": "all",
    "PATCH /api/tools/web": "all",
    "POST /api/tools/web/secret": "all",
    "GET /api/tools/servers/{id}": "look",
    "POST /api/tools/servers": "all",
    "PATCH /api/tools/servers/{id}": "all",
    "DELETE /api/tools/servers/{id}": "all",
    "POST /api/tools/servers/{id}/stop": "answer",
    "POST /api/tools/servers/{id}/retry": "all",
    "POST /api/tools/servers/{id}/secret": "all",
    "POST /api/tools/servers/{id}/sign-in": "mac_only",
    "DELETE /api/tools/servers/{id}/sign-in": "mac_only",
    "GET /api/tools/skills/{id}": "look",
    "PATCH /api/tools/skills/{id}": "all",
    "POST /api/tools/skills/{id}/reveal": "mac_only",
    "POST /api/tools/skill-folders": "mac_only",
    "DELETE /api/tools/skill-folders": "mac_only",
    "POST /api/sessions/{session_id}/reset-care": "all",
    "POST /api/sessions/{session_id}/side": "all",
    "POST /api/sessions/{session_id}/git/draft": "look",
    "GET /api/project/merge-all": "look",
    "POST /api/project/merge-all": "all",
    "DELETE /api/project/merge-all": "answer",
    "POST /api/groups/propose": "look",
    "POST /api/groups": "all",
    "GET /api/groups": "look",
    "GET /api/groups/{group_id}": "look",
    "PATCH /api/groups/{group_id}": "all",
    "POST /api/groups/{group_id}/start": "all",
    "POST /api/groups/{group_id}/land": "all",
    # main.py
    "GET /health": "public",
    "GET /api/pairing": "mac_only",
    "POST /api/pairing": "mac_only",
    "DELETE /api/pairing": "mac_only",
    "GET /api/doctor": "mac_only",
    "POST /api/doctor": "mac_only",
    "GET /api/storage": "mac_only",
    "POST /api/storage": "mac_only",
    "GET /api/diagnostics": "all",
    "GET /api/project/icon": "look",
    "POST /api/project/icon": "all",
    "GET /api/snippets": "all",
    "POST /api/snippets": "all",
    "GET /api/status": "look",
    "GET /api/workspaces": "all",
    "GET /api/sessions": "look",
    "POST /api/sessions": "all",
    "GET /api/sessions/{session_id}": "look",
    "GET /api/sessions/{session_id}/context": "look",
    "POST /api/sessions/{session_id}/context": "all",
    "PATCH /api/sessions/{session_id}": "all",
    "PATCH /api/sessions/{session_id}/steers/{steer_id}": "all",
    "DELETE /api/sessions/{session_id}": "all",
    "POST /api/sessions/{session_id}/undo-delete": "all",
    "GET /api/sessions/{session_id}/changes": "look",
    "GET /api/sessions/{session_id}/page": "look",
    "GET /api/sessions/{session_id}/file": "look",
    "POST /api/approvals/{approval_id}": "answer",
    "POST /api/questions/{question_id}": "answer",
    "WS /ws/events": "look",
    "WS /ws/sessions/{session_id}": "look",
    # local_api.py
    "GET /api/settings": "mac_only",
    "PATCH /api/settings": "mac_only",
    "POST /api/pairing/rotate": "mac_only",
    "GET /api/devices": "mac_only",
    "GET /api/devices/me": "look",
    "PUT /api/devices/me/push": "answer",
    "DELETE /api/devices/me/push": "answer",
    "POST /api/presence": "answer",
    "DELETE /api/devices/me": "look",
    "PATCH /api/devices/{device_id}": "mac_only",
    "DELETE /api/devices/{device_id}": "mac_only",
    "POST /api/lmstudio/start": "mac_only",
    "GET /api/models/loading": "look",
    "POST /api/models/load/cancel": "all",
    "POST /api/models/ready": "all",
    "GET /api/pending": "look",
    # files/api.py
    "GET /api/files/open": "look",
    "PUT /api/files/save": "all",
    "POST /api/files/new": "all",
    "POST /api/files/rename": "all",
    "POST /api/files/delete": "all",
    "POST /api/files/undo": "all",
    "GET /api/files/dropped": "all",
    "POST /api/files/dropped/{id}/back": "all",
    "DELETE /api/files/dropped/{id}": "all",
    "GET /api/files/names": "look",
    "GET /api/files/words": "look",
    "GET /api/files/folder": "look",
    "POST /api/given": "all",
    "GET /api/given/{id}": "all",
    "PUT /api/given/{id}": "all",
    "DELETE /api/given/{id}": "all",
    "GET /api/env": "look",
    "POST /api/env/show": "all",
    "POST /api/env/save": "all",
    "POST /api/env/paste": "all",
    "POST /api/env/make": "all",
    "GET /api/env/kept": "look",
    "POST /api/env/kept/{id}/back": "all",
    "POST /api/secrets/{id}": "all",
    "WS /ws/files": "look",
    # work_api.py
    "POST /api/sessions/{session_id}/seen": "look",
    "POST /api/sessions/{session_id}/do": "answer",
    "GET /api/sessions/{session_id}/agreed": "look",
    "PATCH /api/sessions/{session_id}/agreed": "all",
    "POST /api/sessions/{session_id}/comments": "all",
    "PATCH /api/sessions/{session_id}/comments/{cid}": "all",
    "DELETE /api/sessions/{session_id}/comments/{cid}": "all",
    "GET /api/sessions/{session_id}/checks": "look",
    "POST /api/sessions/{session_id}/checks": "all",
    "DELETE /api/sessions/{session_id}/checks": "answer",
    "GET /api/sessions/{session_id}/clash": "look",
    "POST /api/sessions/{session_id}/fix": "all",
    "POST /api/sessions/{session_id}/land": "all",
    "DELETE /api/sessions/{session_id}/land": "answer",
    "POST /api/sessions/{session_id}/clean-up": "all",
    "GET /api/projects": "look",
    "GET /api/project": "look",
    "PATCH /api/project": "all",
    "GET /api/project/piece": "look",
    "POST /api/project/clone": "all",
    "POST /api/project/init": "mac_only",
    "GET /api/project/checkpoints": "look",
    "POST /api/project/checkpoints": "all",
    "POST /api/project/checkpoints/{id}/preview": "look",
    "POST /api/project/checkpoints/{id}/restore": "all",
    "GET /api/running": "look",
    "POST /api/running/stop": "all",
    "POST /api/races": "all",
    "GET /api/races/{race_id}": "look",
    "POST /api/races/{race_id}/keep": "all",
    "POST /api/races/{race_id}/remove-loser": "all",
    # agents_api.py
    "GET /api/agents": "look",
    "POST /api/agents/accounts": "mac_only",
    "DELETE /api/agents/accounts/{id}": "mac_only",
    "POST /api/agents/acp": "mac_only",
    "DELETE /api/agents/acp/{id}": "mac_only",
    "POST /api/agents/endpoints": "mac_only",
    "PATCH /api/agents/endpoints/{id}": "mac_only",
    "DELETE /api/agents/endpoints/{id}": "mac_only",
    "POST /api/agents/endpoints/{id}/test": "mac_only",
    "GET /api/agents/events": "mac_only",
    "GET /api/agents/mcp": "look",
    "PATCH /api/agents/mcp": "mac_only",
    "POST /api/agents/mcp/rotate": "mac_only",
    "POST /api/agents/mcp/requests/{id}": "answer",
    "POST /api/agents/{id}/install": "all",
    "POST /api/agents/{id}/update": "all",
    "GET /api/agents/{id}/update": "all",
    "POST /api/agents/{id}/sign-in": "all",
    "DELETE /api/agents/{id}/sign-in": "all",
    "POST /api/agents/{id}/sign-in/terminal": "mac_only",
    "POST /api/sure": "look",
    # computer/api.py
    "GET /api/computer/active": "mac_only",
    "POST /api/computer/stop": "mac_only",
    "GET /api/computer/grants": "mac_only",
    "GET /api/computer/learned": "mac_only",
    "DELETE /api/computer/learned/{id}": "mac_only",
    "POST /api/computer/revoke": "mac_only",
    "GET /api/computer": "look",
    "PATCH /api/computer": "all",
    "POST /api/computer/permissions": "mac_only",
    "GET /api/permissions": "all",
    "POST /api/permissions": "mac_only",
    "GET /api/permissions/folders": "mac_only",
    "POST /api/permissions/folders": "mac_only",
    "GET /api/computer/apps": "look",
    "GET /api/sessions/{session_id}/computer": "look",
    "PATCH /api/sessions/{session_id}/computer": "all",
    "POST /api/sessions/{session_id}/computer/front": "mac_only",
    "PUT /api/sessions/{session_id}/computer/allowed/{what}": "all",
    "DELETE /api/sessions/{session_id}/computer/allowed/{what:path}": "all",
    "GET /api/sessions/{session_id}/computer/picture": "look",
    "GET /api/sessions/{session_id}/computer/pictures/{name}": "look",
    # git_api.py
    "GET /api/sessions/{session_id}/git": "look",
    "POST /api/sessions/{session_id}/git/commit": "all",
    "POST /api/sessions/{session_id}/git/push": "all",
    "GET /api/sessions/{session_id}/git/incoming": "all",
    "POST /api/sessions/{session_id}/git/incoming": "all",
    "POST /api/sessions/{session_id}/git/bring-back": "all",
    "POST /api/sessions/{session_id}/git/branch": "all",
    "POST /api/sessions/{session_id}/git/pull-request": "all",
    "GET /api/sessions/{session_id}/restore": "look",
    "POST /api/sessions/{session_id}/restore": "all",
    "POST /api/sessions/{session_id}/rewind": "all",
    "POST /api/sessions/{session_id}/fork": "all",
    "POST /api/sessions/{session_id}/outbox": "all",
    # localmodels/routes.py
    "GET /api/models": "look",
    "POST /api/models/load": "all",
    "POST /api/models/unload": "all",
    "GET /api/models/settings": "look",
    "PATCH /api/models/settings": "mac_only",
    "POST /api/models/places": "mac_only",
    "DELETE /api/models/places": "mac_only",
    "GET /api/models/suggested": "look",
    "GET /api/models/search": "look",
    "GET /api/models/downloads": "look",
    "POST /api/models/downloads": "all",
    "POST /api/models/helper": "all",
    "POST /api/models/downloads/{id}": "all",
    "POST /api/models/trash": "all",
    "GET /api/voices": "look",
    "PUT /api/voices/choice": "all",
    "POST /api/voices/download": "all",
    "DELETE /api/voices/download": "all",
    "DELETE /api/voices": "all",
    "GET /api/voices/{voice}/sample": "look",
    "POST /api/voices/speak": "look",
    "POST /api/models/reveal": "mac_only",
    # places/cloud.py
    "GET /api/cloud/folders": "all",
    "POST /api/cloud/list": "all",
    "POST /api/cloud/push": "all",
    "POST /api/cloud/start": "all",
    "POST /api/cloud/send": "all",
    "POST /api/cloud/bring": "all",
    # places/api.py
    "GET /api/places": "look",
    "GET /api/places/{place_id}": "look",
    "GET /api/places/{place_id}/sessions": "mac_only",
    "POST /api/places/{place_id}/sessions": "mac_only",
    "POST /api/places/ssh": "mac_only",
    "POST /api/places/{place_id}/install": "mac_only",
    "DELETE /api/places/{place_id}/helper": "mac_only",
    "DELETE /api/places/{place_id}": "mac_only",
    "POST /api/places/{place_id}/ports": "all",
    "DELETE /api/places/{place_id}/ports/{tunnel_id}": "all",
    "WS /ws/places/tunnel/{port}": "all",
    "POST /api/sessions/{session_id}/move": "all",
    "POST /api/sessions/{session_id}/move/reclaim": "all",
    "POST /api/places/move/receive": "all",
    "POST /api/places/move/finalize": "all",
    "POST /api/places/move/abort": "all",
}


def _connection(
    *,
    host: str | None = "127.0.0.1",
    authorization: str | None = f"Bearer {_TOKEN}",
    token: str = _TOKEN,
    callers: Any = None,
    extra_scope: dict[str, Any] | None = None,
    with_app: bool = True,
) -> HTTPConnection:
    headers = []
    if authorization is not None:
        headers.append((b"authorization", authorization.encode("latin-1")))
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": headers,
        "client": (host, 50000) if host is not None else None,
    }
    if with_app:
        app = FastAPI()
        app.state.config = ServerConfig(token=token)
        app.state.callers = callers
        scope["app"] = app
    if extra_scope:
        scope.update(extra_scope)
    return HTTPConnection(scope)


async def test_the_key_of_the_app_counts_for_nobody_else() -> None:
    """An app that makes a key for each run of its helper. `hyg` has the saved one."""
    app_port, others = 50000, Mock(problem=AsyncMock(return_value=None), is_app=Mock(side_effect=lambda host, port: port == 50000))

    async def said(key: str, port: int, *, callers: Any = others) -> tuple[bool, str | None]:
        connection = _connection(authorization=f"Bearer {key}", callers=callers, extra_scope={"client": ("127.0.0.1", port)})
        connection.app.state.app_key = "made-for-this-run-only"
        return is_known_key(key, connection.app.state), await problem_with_peer(connection, key)

    assert await said("made-for-this-run-only", app_port) == (True, None)
    assert await said("made-for-this-run-only", 50001) == (True, FROM_AN_AGENT)
    assert await said(_TOKEN, 50001) == (True, None)
    # Nobody sees who calls, so the saved key isn't enough.
    assert (await said(_TOKEN, 50001, callers=None))[0] is False
    # The person starts over with the phones, which makes a new key in the file. The app goes on.
    connection = _connection(token="another-key-in-the-file", callers=others)
    connection.app.state.app_key = "made-for-this-run-only"
    assert is_known_key("made-for-this-run-only", connection.app.state)
    assert not is_known_key(_TOKEN, connection.app.state)


def _with_scope(app: Any, extra: dict[str, Any]) -> Any:
    async def wrapper(scope: Scope, receive: Receive, send: Send) -> None:
        scope.update(extra)
        await app(scope, receive, send)

    return wrapper


@asynccontextmanager
async def _running_helper(tmp_path: Path) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, int]]:
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    listener = free_socket()
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config,
        db=Database(tmp_path / "db"),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=False,
        network=listener,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://mac",
            headers={"Authorization": f"Bearer {config.token}"},
        ) as mac:
            yield app, mac, listener.getsockname()[1]


async def _pair_with(
    mac: httpx.AsyncClient, port: int, *, kind: str = "phone", rights: str = "all", **about: Any
) -> tuple[Keys, DoorPhone]:
    answer = await mac.post("/api/pairing", json={"kind": kind, "rights": rights})
    assert answer.status_code == 200, answer.text
    keys = Keys.from_code(answer.json()["pairing_uri"])
    phone = await DoorPhone.connect(keys, port, **about)
    # The helper knows it once its first words are there. Its own requests always come after them,
    # those that a test hands to the app directly would not.
    async with asyncio.timeout(10):
        while keys.id not in {row["id"] for row in (await mac.get("/api/devices")).json()["devices"]}:
            await asyncio.sleep(0.01)
    return keys, phone


def test_caller_rights_and_may_see_keys() -> None:
    guest = _connection(extra_scope={"guest": "g1", "phone": "p1", "rights": "all"})
    assert caller_rights(guest) is None
    assert may_see_keys(guest) is False

    for level in ("look", "answer", "all"):
        conn = _connection(extra_scope={"phone": "p1", "rights": level})
        assert caller_rights(conn) == level
        assert may_see_keys(conn) is (level == "all")

    for bad in (None, "guest", "mac_only", "admin"):
        extra: dict[str, Any] = {"phone": "p1"}
        if bad is not None:
            extra["rights"] = bad
        conn = _connection(extra_scope=extra)
        assert caller_rights(conn) is None
        assert may_see_keys(conn) is False

    mac = _connection()
    assert caller_rights(mac) == "mac_only"
    assert may_see_keys(mac) is True

    unverified = _connection(callers=object())
    assert caller_rights(unverified) is None
    assert may_see_keys(unverified) is False

    verified = _connection(callers=object(), extra_scope={MAC_VERIFIED_SCOPE_KEY: True})
    assert caller_rights(verified) == "mac_only"

    assert caller_rights(_connection(authorization=None)) is None
    assert caller_rights(_connection(authorization="Bearer wrong")) is None
    assert caller_rights(_connection(host="192.168.1.20")) is None
    assert caller_rights(_connection(host="wormhole")) is None
    assert caller_rights(_connection(host=None)) is None
    assert caller_rights(_connection(with_app=False)) is None

    # Attached devices registry is authoritative over stale scope rights.
    live_conn = _connection(extra_scope={"phone": "p1", "rights": "look"})
    live_conn.scope["app"].state.devices = type("_Book", (), {"rights_of": staticmethod(lambda _: "all")})()
    assert caller_rights(live_conn) == "all"
    assert may_see_keys(live_conn) is True
    live_conn.scope["app"].state.devices = type("_Book", (), {"rights_of": staticmethod(lambda _: None)})()
    assert caller_rights(live_conn) is None
    assert may_see_keys(live_conn) is False


def test_verify_route_scopes_and_existing_routes(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        allow("bogus")

    good = FastAPI(openapi_url=None)
    for scope in ("public", "guest", "look", "answer", "all", "mac_only"):
        good.add_api_route(f"/{scope}", lambda: {"ok": True}, dependencies=[allow(scope)])

    @good.websocket("/ws/ok", dependencies=[allow("look")])
    async def _ws_ok(ws: WebSocket) -> None:
        await ws.accept()
        await ws.close()

    verify_route_scopes(good)

    untagged_http = FastAPI(openapi_url=None)
    untagged_http.add_api_route("/open", lambda: {"ok": True})
    with pytest.raises(RuntimeError, match="GET /open"):
        verify_route_scopes(untagged_http)

    untagged_ws = FastAPI(openapi_url=None)

    @untagged_ws.websocket("/ws/open")
    async def _ws_open(ws: WebSocket) -> None:
        await ws.close()

    with pytest.raises(RuntimeError, match="WS /ws/open"):
        verify_route_scopes(untagged_ws)

    raw_app = FastAPI(openapi_url=None)
    raw_app.routes.append(Route("/raw", lambda request: None))  # type: ignore[arg-type]
    raw_app.routes.append(WebSocketRoute("/ws/raw", lambda ws: None))  # type: ignore[arg-type]
    raw_app.routes.append(Mount("/sub", app=FastAPI(openapi_url=None)))
    with pytest.raises(RuntimeError, match="GET /raw") as exc_info:
        verify_route_scopes(raw_app)
    assert "WS /ws/raw" in str(exc_info.value)
    assert "Mount /sub" in str(exc_info.value)

    conflict = FastAPI(openapi_url=None)
    conflict.add_api_route("/both", lambda: {"ok": True}, dependencies=[allow("look"), allow("all")])
    with pytest.raises(RuntimeError, match="conflicting scopes"):
        verify_route_scopes(conflict)

    config = ServerConfig(token=_TOKEN, default_workspace=str(tmp_path))
    app = create_app(config=config, enable_mdns=False, enable_wormhole=False)
    actual: dict[str, list[str]] = {}
    for route in app.routes:
        methods = getattr(route, "methods", ["WS"])
        for method in methods:
            actual[f"{method} {route.path}"] = route_scopes(route)
    for key, expected in _EXPECTED_SCOPES.items():
        assert key in actual, f"Missing route {key}"
        assert actual[key] == [expected], f"{key}: expected [{expected}], got {actual[key]}"


def test_startup_rejects_undeclared_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unguarded(app: FastAPI, *_: Any) -> None:
        app.add_api_route("/unmarked", lambda: None)
        app.add_api_websocket_route("/ws/unmarked", lambda: None)

    monkeypatch.setattr("hypergravity_server.main.register_search_routes", unguarded)
    with pytest.raises(RuntimeError, match="GET /unmarked") as failure:
        create_app(config=ServerConfig(token=_TOKEN, default_workspace=str(tmp_path)),
                   enable_mdns=False, enable_wormhole=False)
    assert "WS /ws/unmarked" in str(failure.value)


async def test_computer_rights_on_paired_phones(tmp_path: Path) -> None:
    async with _running_helper(tmp_path) as (app, mac, port):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
        path = f"/api/sessions/{sid}/computer"
        app.state.computer.desk(sid).record.keep_picture("pictures/1-before.jpg", b"window")
        for level in ("look", "answer", "all"):
            _, phone = await _pair_with(mac, port, rights=level)
            try:
                assert (await phone.get(path)).json()["is_on"] is True
                assert (await phone.get(path + "/pictures/1-before.jpg")).status == 200
                assert (await phone.request("POST", "/api/computer/permissions", json={"ask": "screen"})).status == 403
                assert (await phone.get("/api/permissions")).status == (200 if level == "all" else 403)
                assert (await phone.get("/api/permissions/folders")).status == 403
                assert (await phone.request("POST", "/api/permissions", json={"states": {}})).status == 403
                for route in ("active", "grants"):
                    assert (await phone.get(f"/api/computer/{route}")).status == 403
                for route in ("stop", "revoke"):
                    assert (await phone.request("POST", f"/api/computer/{route}", json={})).status == 403
                proposed = {"method": "PATCH", "path": path, "body": {"is_on": True}}
                preview = await phone.request("POST", "/api/sure", json=proposed)
                assert preview.status == (200 if level == "all" else 403)
                close = {"method": "DELETE", "path": "/api/terminals/one"}
                assert (await phone.request("POST", "/api/sure", json=close)).status == 403
                for switched in (path, "/api/computer"):
                    switch = await phone.request("PATCH", switched, json={"is_on": True})
                    assert switch.status == (200 if level == "all" else 403)
                answer = await phone.request("POST", "/api/approvals/missing", json={"decision": "approve"})
                assert answer.status == (403 if level == "look" else 404)
            finally:
                await phone.leave()


async def test_viewer_can_preview_but_cannot_save_a_group(tmp_path: Path) -> None:
    from office import make_repo

    project = make_repo(tmp_path / "project")
    async with _running_helper(tmp_path) as (_, mac, port):
        session = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        _, viewer = await _pair_with(mac, port, rights="look")
        try:
            draft = await viewer.request("POST", f"/api/sessions/{session}/git/draft", json={"kind": "commit"})
            assert draft.status == 200 and draft.json()["source"] == "git"
            proposed = await viewer.request("POST", "/api/groups/propose", json={
                "project": str(project), "plan_steps": [{"title": "Read a.txt"}, {"title": "Read b.txt"}],
            })
            assert proposed.status == 200 and proposed.json()["state"] == "draft"
            assert (await mac.get("/api/groups/" + proposed.json()["id"])).status_code == 404
        finally:
            await viewer.leave()


def test_guest_scope_http_and_ws() -> None:
    app = FastAPI(openapi_url=None)
    app.state.config = ServerConfig(token=_TOKEN)
    app.state.callers = None

    @app.get("/guest", dependencies=[allow("guest")])
    async def guest_only() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/look", dependencies=[allow("look")])
    async def look_only() -> dict[str, bool]:
        return {"ok": True}

    @app.websocket("/ws/guest", dependencies=[allow("guest")])
    async def ws_guest(ws: WebSocket) -> None:
        await ws.accept()
        await ws.send_json({"ok": True})
        await ws.close()

    @app.websocket("/ws/look", dependencies=[allow("look")])
    async def ws_look(ws: WebSocket) -> None:
        await ws.accept()
        await ws.send_json({"ok": True})
        await ws.close()

    headers = {"Authorization": f"Bearer {_TOKEN}"}
    local = ("127.0.0.1", 50000)

    guest_client = TestClient(_with_scope(app, {"guest": "g1"}), client=local)
    assert guest_client.get("/guest").status_code == 200
    assert guest_client.get("/look", headers=headers).status_code == 403
    with guest_client.websocket_connect("/ws/guest") as ws:
        assert ws.receive_json() == {"ok": True}
    with pytest.raises(WebSocketDisconnect) as refused, guest_client.websocket_connect("/ws/look", headers=headers):
        pytest.fail("guest entered look socket")
    assert refused.value.code == 4403

    mac_client = TestClient(app, client=local)
    assert mac_client.get("/guest", headers=headers).status_code == 403
    assert mac_client.get("/look", headers=headers).status_code == 200
    with pytest.raises(WebSocketDisconnect) as refused, mac_client.websocket_connect("/ws/guest", headers=headers):
        pytest.fail("mac entered guest socket")
    assert refused.value.code == 4403

    for level in ("look", "answer", "all"):
        dev_client = TestClient(_with_scope(app, {"phone": "p1", "rights": level}), client=local)
        assert dev_client.get("/guest").status_code == 403
        assert dev_client.get("/look").status_code == 200


async def test_invitations_bind_kind_and_rights_server_side(tmp_path: Path) -> None:
    async with _running_helper(tmp_path) as (app, mac, port):
        assert (await mac.post("/api/pairing", json={"kind": "mac", "rights": "mac_only"})).status_code == 422
        assert (await mac.post("/api/pairing", json={"kind": "tablet", "rights": "look"})).status_code == 422
        assert (await mac.post("/api/pairing", json={"kind": "mac"})).status_code == 422
        assert (await mac.post("/api/pairing", json={})).status_code == 422

        mac_default_secret = decode_key(app.state.devices.invite(kind="mac"))
        mac_default_entry = app.state.devices._invitations[secret_id(mac_default_secret)]
        assert len(mac_default_entry) == 4 and mac_default_entry[2:] == ("mac", "look")

        default_pair = await mac.post("/api/pairing")
        assert default_pair.status_code == 200
        assert (default_pair.json()["kind"], default_pair.json()["rights"]) == ("phone", "all")

        invite_res = await mac.post("/api/pairing", json={"kind": "mac", "rights": "look"})
        assert invite_res.status_code == 200
        keys = Keys.from_code(invite_res.json()["pairing_uri"])
        stored = app.state.devices._invitations[secret_id(keys.secret)]
        assert len(stored) == 4 and stored[2:] == ("mac", "look")

        phone = await DoorPhone.connect(keys, port, name=" ", kind="phone", rights="all")
        try:
            me = (await phone.get("/api/devices/me")).json()
            assert me == {"id": keys.id, "kind": "mac", "rights": "look", "route": None}
            (row,) = [r for r in (await mac.get("/api/devices")).json()["devices"] if r["id"] == keys.id]
            assert (row["name"], row["kind"], row["rights"]) == ("Computer", "mac", "look")
        finally:
            await phone.leave()

        # Tampered or explicitly null saved rights fail closed on reconnect and meeting.
        for bad_rights in ("mac_only", None):
            app.state.config.devices[keys.id]["rights"] = bad_rights
            assert app.state.devices.rights_of(keys.id) is None
            with pytest.raises(NotKnown):
                app.state.devices.meet(keys.greet().hello)


def test_legacy_device_without_rights_migrates_to_all(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    config = load_or_create_config(cfg_path)
    book = Devices(config)
    keys = Keys(decode_key(book.public_key), decode_key(book.invite()))
    # Seed a legacy entry with no kind or rights fields.
    config.devices[keys.id] = {
        "key": encode_key(public(keys.own)),
        "secret": encode_key(keys.secret),
        "name": "Old Phone",
        "model": "iPhone",
        "app": "2",
        "paired_at": "2026-01-01T00:00:00Z",
        "last_seen": "2026-01-01T00:00:00Z",
    }
    assert book.rights_of(keys.id) == "all"
    assert book.kind_of(keys.id) == "phone"
    (row,) = book.summary()
    assert (row["kind"], row["rights"]) == ("phone", "all")


def test_legacy_device_reconnects_on_full_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "config.json"
    config = load_or_create_config(cfg_path)
    book = Devices(config)
    keys = Keys(decode_key(book.public_key), decode_key(book.invite()))
    config.devices[keys.id] = {
        "key": encode_key(public(keys.own)),
        "secret": encode_key(keys.secret),
        "name": "Old Phone",
        "model": "iPhone",
        "app": "2",
        "paired_at": "2026-01-01T00:00:00Z",
        "last_seen": "2026-01-01T00:00:00Z",
    }
    guest = book.meet(keys.greet().hello)

    def full(_: dict[str, Any]) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(devices_module, "update_saved_config", full)
    visit = type("_Visit", (), {"address": "192.168.1.20", "device": "", "end": lambda self: None})()
    book.welcome(guest, {"name": "Old Phone", "model": "iPhone", "app": "2"}, visit)
    assert visit.device == keys.id
    (row,) = book.summary()
    assert (row["connected"], row["kind"], row["rights"]) == (True, "phone", "all")


async def test_devices_me_patch_rights_and_downgrade_closes_sockets(tmp_path: Path) -> None:
    async with _running_helper(tmp_path) as (app, mac, port):
        changed: list[str] = []
        app.state.devices.on_change = changed.append

        mac_me = await mac.get("/api/devices/me")
        assert mac_me.status_code == 200
        assert mac_me.json() == {"id": "mac", "kind": "mac", "rights": "mac_only", "route": None}

        keys, dev = await _pair_with(mac, port, kind="mac", rights="all", name="Studio")
        session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
        live = await dev.websocket(f"/ws/sessions/{session}")
        await live.send_json({"type": "ping"})
        assert await live.receive_json() == {"type": "pong"}

        # GET /api/devices/me reports the route of the calling connection.
        for host, expected_route in (
            ("192.168.1.20", "lan"),
            ("100.100.1.1", "tailscale"),
            ("wormhole", "relay"),
        ):
            transport = httpx.ASGITransport(
                app=_with_scope(app, {"phone": keys.id, "rights": "all"}),
                client=(host, 50000),
            )
            async with httpx.AsyncClient(transport=transport, base_url="http://phone") as remote:
                me_res = await remote.get("/api/devices/me")
                assert me_res.status_code == 200
                assert me_res.json() == {
                    "id": keys.id,
                    "kind": "mac",
                    "rights": "all",
                    "route": expected_route,
                }

        # Even an `all` remote device cannot patch rights.
        assert (await dev.request("PATCH", f"/api/devices/{keys.id}", json={"rights": "look"})).status == 403
        assert (await mac.patch("/api/devices/missing", json={"rights": "look"})).status_code == 404
        assert (await mac.patch(f"/api/devices/{keys.id}", json={"rights": "mac_only"})).status_code == 422

        # Register push so downgrade to look must clear it.
        push_res = await dev.request(
            "PUT",
            "/api/devices/me/push",
            json={"apns_token": "a" * 64, "environment": "sandbox", "level": "needs_you"},
        )
        assert push_res.status == 200
        (before_row,) = [r for r in (await mac.get("/api/devices")).json()["devices"] if r["id"] == keys.id]
        assert before_row["has_push"] is True

        # Downgrading closes open sockets, clears push, reports fresh last_seen, and fires on_change.
        app.state.config.devices[keys.id]["last_seen"] = "2020-01-01T00:00:00Z"
        patch = await mac.patch(f"/api/devices/{keys.id}", json={"rights": "look"})
        assert patch.status_code == 200
        body = patch.json()
        assert body["rights"] == "look"
        assert body["has_push"] is False
        assert body["connected"] is False
        assert body["last_seen"] != "2020-01-01T00:00:00Z"
        assert body["last_seen"] == app.state.config.devices[keys.id]["last_seen"]
        (after_row,) = [r for r in (await mac.get("/api/devices")).json()["devices"] if r["id"] == keys.id]
        assert after_row["has_push"] is False
        assert changed == [keys.id]
        with pytest.raises(Left):
            await live.receive_json()

        # Reconnects with new rights; look device cannot access `all` routes or WS events yet.
        look_dev = await DoorPhone.connect(keys, port, name="Studio")
        assert (await look_dev.get("/api/devices/me")).json()["rights"] == "look"
        assert (await look_dev.get("/api/workspaces")).status == 403
        live_ws = await look_dev.websocket(f"/ws/sessions/{session}")
        await live_ws.send_json({"type": "cancel_steer", "steer_id": "missing"})
        assert await live_ws.receive_json() == {"type": "error", "message": words.INSUFFICIENT_RIGHTS}

        # Upgrading applies immediately on the open connection and WS without disconnecting it.
        upgrade = await mac.patch(f"/api/devices/{keys.id}", json={"rights": "all"})
        assert upgrade.status_code == 200 and upgrade.json()["rights"] == "all"
        assert changed == [keys.id, keys.id]
        assert (await look_dev.get("/api/devices/me")).json()["rights"] == "all"
        assert (await look_dev.get("/api/workspaces")).status == 200
        await live_ws.send_json({"type": "cancel_steer", "steer_id": "missing"})
        assert await live_ws.receive_json() == {"type": "error", "message": "Queued steer not found: missing"}
        live_ws.close()

        # A look device can still unpair itself via DELETE /api/devices/me.
        self_keys, self_look = await _pair_with(mac, port, kind="phone", rights="look", name="Viewer")
        assert (await self_look.get("/api/devices/me")).json()["rights"] == "look"
        with pytest.raises(Left):
            await self_look.request("DELETE", "/api/devices/me")
        with pytest.raises(Refused):
            await DoorPhone.connect(self_keys, port)
        assert all(r["id"] != self_keys.id for r in (await mac.get("/api/devices")).json()["devices"])

        with pytest.raises(Left):
            await look_dev.request("DELETE", "/api/devices/me")
        with pytest.raises(Refused):
            await DoorPhone.connect(keys, port)


async def test_push_blocks_look_devices_across_race_and_restart(tmp_path: Path) -> None:
    push_body = {
        "apns_token": "a" * 64,
        "live_activity_token": "b" * 32,
        "environment": "sandbox",
        "level": "also_ready",
    }
    for stage in ("get_device_push", "upsert_device_push"):
        stage_dir = tmp_path / stage
        stage_dir.mkdir()
        async with _running_helper(stage_dir) as (app, mac, port):
            keys, dev = await _pair_with(mac, port, kind="phone", rights="answer", name="Phone")
            entered = asyncio.Event()
            release = asyncio.Event()
            orig = getattr(app.state.db, stage)

            async def paused(*args: Any, **kwargs: Any) -> Any:
                if stage == "upsert_device_push":
                    result = await orig(*args, **kwargs)
                    entered.set()
                    await release.wait()
                    return result
                entered.set()
                await release.wait()
                return await orig(*args, **kwargs)

            setattr(app.state.db, stage, paused)
            try:
                transport = httpx.ASGITransport(
                    app=_with_scope(app, {"phone": keys.id, "rights": "answer"}),
                    client=("127.0.0.1", 50000),
                )
                async with httpx.AsyncClient(transport=transport, base_url="http://phone") as phone:
                    push_task = asyncio.create_task(phone.put("/api/devices/me/push", json=push_body))
                    await entered.wait()
                    patch = await mac.patch(f"/api/devices/{keys.id}", json={"rights": "look"})
                    assert patch.status_code == 200 and patch.json()["has_push"] is False
                    release.set()
                    push_res = await push_task
            finally:
                setattr(app.state.db, stage, orig)
                await dev.leave()

            assert push_res.status_code == 403, stage
            assert await app.state.db.get_device_push(keys.id) is None, stage
            assert keys.id not in app.state.notifications.push_device_ids(), stage
            assert keys.id not in app.state.notifications._devices, stage
            assert keys.id not in app.state.notifications._live_active, stage

    reload_dir = tmp_path / "reload"
    reload_dir.mkdir()
    shared_db = reload_dir / "db"
    seed_db = Database(shared_db)
    await seed_db.init()
    config = load_or_create_config()
    config.default_workspace = str(reload_dir)
    listener_a = free_socket()
    models_a = MockLMStudioClient()
    models_a.base_url = "http://127.0.0.1:9"
    app_a = create_app(
        config=config,
        db=seed_db,
        lmstudio=models_a,
        enable_mdns=False,
        enable_wormhole=False,
        network=listener_a,
    )
    async with app_a.router.lifespan_context(app_a):
        transport_a = httpx.ASGITransport(app=app_a, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(
            transport=transport_a,
            base_url="http://mac",
            headers={"Authorization": f"Bearer {config.token}"},
        ) as mac:
            port_a = listener_a.getsockname()[1]
            look_keys, look_dev = await _pair_with(mac, port_a, kind="phone", rights="look", name="Viewer")
            ans_keys, ans_dev = await _pair_with(mac, port_a, kind="phone", rights="answer", name="Responder")
            await look_dev.leave()
            await ans_dev.leave()

    # Seed push rows for both devices before restarting the helper.
    for dev_id in (look_keys.id, ans_keys.id):
        await seed_db.upsert_device_push(
            dev_id,
            apns_token="a" * 64,
            live_activity_token="b" * 32,
            live_activity_start_token=None,
            environment="sandbox",
            level="also_ready",
        )

    listener_b = free_socket()
    models_b = MockLMStudioClient()
    models_b.base_url = "http://127.0.0.1:9"
    app_b = create_app(
        config=config,
        db=Database(shared_db),
        lmstudio=models_b,
        enable_mdns=False,
        enable_wormhole=False,
        network=listener_b,
    )
    async with app_b.router.lifespan_context(app_b):
        notif = app_b.state.notifications
        assert look_keys.id not in notif.push_device_ids()
        assert look_keys.id not in notif._devices
        assert look_keys.id not in notif._live_active
        assert await app_b.state.db.get_device_push(look_keys.id) is None
        assert ans_keys.id in notif.push_device_ids()
        assert ans_keys.id in notif._live_active

        # Direct set_rights bypasses update_device's clear_device call.
        app_b.state.devices.set_rights(ans_keys.id, "look")
        assert notif.push_device_ids() == set()
        assert notif._eligible_alert_devices("needs_you") == []

        sent: list[str] = []

        async def forbid_send(*args: Any, **kwargs: Any) -> bool:
            sent.append("send")
            return True

        notif._send_box = forbid_send  # type: ignore[method-assign]
        notif._send_live_activity = forbid_send  # type: ignore[method-assign]
        notif._overflow[ans_keys.id] = [
            _OverflowItem(event_id="e1", session_id="s1", state="needs_you")
        ]
        notif._pending_dismiss[ans_keys.id] = ["e1"]
        notif._pending_clear_session[ans_keys.id] = "s1"
        await notif._flush_overflow(ans_keys.id, 0)
        await notif._flush_clear(ans_keys.id, 0)
        await notif._flush_live(ans_keys.id, 0)
        assert sent == []
        assert ans_keys.id not in notif._pending_dismiss


async def test_file_and_secret_routes_recheck_rights_after_watch_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    (project / "note.txt").write_text("before\n", encoding="utf-8")
    (project / ".env").write_text("API_KEY=old\n", encoding="utf-8")
    (project / ".env.example").write_text("NEW_KEY=\n", encoding="utf-8")

    async with _running_helper(tmp_path) as (app, mac, port):
        session = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        keys, dev = await _pair_with(mac, port, kind="phone", rights="all", name="Owner")
        real_wait = files_api._wait_for_watches

        async def wait_then_downgrade(state: Any) -> None:
            await real_wait(state)
            app.state.devices.set_rights(keys.id, "answer")

        monkeypatch.setattr(files_api, "_wait_for_watches", wait_then_downgrade)
        cases = (
            ("PUT", f"/api/files/save?session={session}", {"path": "note.txt", "text": "after\n"}),
            ("POST", f"/api/files/dropped/missing/back?session={session}", {}),
            ("POST", f"/api/env/save?session={session}", {"path": ".env", "set": {"API_KEY": "new"}}),
            ("POST", f"/api/env/paste?session={session}", {"path": ".env", "text": "API_KEY=new\n"}),
            ("POST", f"/api/env/make?session={session}", {"path": ".env.example"}),
            ("POST", f"/api/env/kept/missing/back?session={session}", {}),
            ("POST", "/api/secrets/missing", {"value": "new"}),
        )
        try:
            transport = httpx.ASGITransport(
                app=_with_scope(app, {"phone": keys.id, "rights": "all"}),
                client=("127.0.0.1", 50000),
            )
            async with httpx.AsyncClient(transport=transport, base_url="http://phone") as phone:
                for method, path, body in cases:
                    app.state.devices.set_rights(keys.id, "all")
                    res = await phone.request(method, path, json=body)
                    assert res.status_code == 403, f"{method} {path}: {res.text}"
                    assert res.json()["detail"] == words.INSUFFICIENT_RIGHTS
            assert (project / "note.txt").read_text(encoding="utf-8") == "before\n"
            assert (project / ".env").read_text(encoding="utf-8") == "API_KEY=old\n"
        finally:
            await dev.leave()


async def test_route_enforcement_for_look_and_answer(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    secret = "super-secret-value-12345"
    (project / ".env").write_text(f"API_KEY={secret}\n", encoding="utf-8")
    (project / "note.txt").write_text("hello\n", encoding="utf-8")

    async with _running_helper(tmp_path) as (app, mac, port):
        session = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        await app.state.db.create_external_mcp_request(
            request_id="req-bring-1",
            project_path=str(project),
            session_id=session,
            kind="bring_in",
            prompt="Bring in?",
            options=["approve", "reject"],
            message=None,
            status="pending",
        )

        _, look = await _pair_with(mac, port, kind="phone", rights="look", name="Viewer")
        _, answer = await _pair_with(mac, port, kind="phone", rights="answer", name="Responder")
        _, full = await _pair_with(mac, port, kind="phone", rights="all", name="Owner")
        try:
            # Look can read and watches sockets, with secrets redacted.
            assert (await look.get("/api/status")).status == 200
            assert (await look.get("/api/sessions")).status == 200
            assert (await look.get(f"/api/sessions/{session}")).status == 200
            file_res = await look.get(f"/api/sessions/{session}/file?path=.env")
            assert file_res.status == 200
            assert secret not in file_res.json()["content"]
            assert "(hidden:" in file_res.json()["content"]

            open_res = await look.get(f"/api/files/open?session={session}&path=.env")
            assert open_res.status == 200
            assert open_res.json()["text"] is None
            assert (await look.get(f"/api/files/open?session={session}&path=.env&as_text=true")).status == 403
            assert (await answer.get(f"/api/files/open?session={session}&path=.env&as_text=true")).status == 403
            full_open = await full.get(f"/api/files/open?session={session}&path=.env&as_text=true")
            assert full_open.status == 200 and secret in full_open.json()["text"]
            assert (await look.get(f"/api/env?session={session}")).status == 200
            assert (await look.get(f"/api/env/kept?session={session}")).status == 200
            (await look.websocket("/ws/files")).close()
            (await look.websocket("/ws/events")).close()

            look_ws = await look.websocket(f"/ws/sessions/{session}")
            await look_ws.send_json({"type": "ping"})
            assert await look_ws.receive_json() == {"type": "pong"}
            await look_ws.send_json({"type": "stop_generation"})
            err = await look_ws.receive_json()
            assert err["type"] == "error" and err["message"] == words.INSUFFICIENT_RIGHTS
            look_ws.close()

            for method, path, body in (
                ("POST", "/api/sessions", {}),
                ("PATCH", f"/api/sessions/{session}", {"title": "New"}),
                ("DELETE", f"/api/sessions/{session}", None),
                ("GET", "/api/workspaces", None),
                ("POST", "/api/tools/servers/missing/stop", None),
                ("PATCH", "/api/tools/web", {}),
                ("POST", "/api/tools/mcp-app/call", {}),
                ("POST", f"/api/sessions/{session}/reset-care", None),
                ("DELETE", "/api/project/merge-all", None),
                ("POST", "/api/approvals/missing", {"decision": "approve"}),
                ("POST", "/api/questions/missing", {"answer": "yes"}),
                ("POST", f"/api/sessions/{session}/do", {"do": "allow", "asks": "a1"}),
                ("DELETE", f"/api/sessions/{session}/checks", None),
                ("PUT", "/api/devices/me/push", {}),
                ("POST", "/api/presence", {"active": True}),
                ("PUT", f"/api/files/save?session={session}", {"path": "note.txt", "text": "x"}),
                ("POST", f"/api/env/show?session={session}", {"path": ".env", "name": "API_KEY"}),
                ("POST", f"/api/env/save?session={session}", {"path": ".env", "set": {"API_KEY": "x"}}),
                ("POST", f"/api/env/paste?session={session}", {"path": ".env", "text": "API_KEY=x"}),
                ("POST", "/api/secrets/s1", {"refused": True}),
                ("POST", f"/api/project/init?path={project}", None),
                ("GET", "/api/devices", None),
            ):
                assert (await look.request(method, path, json=body)).status == 403, f"look {method} {path}"

            assert (await look.get("/api/tools")).status == 200
            assert (await answer.request("POST", "/api/tools/mcp-app/call", json={})).status == 403
            assert (await answer.request("POST", "/api/tools/servers/missing/stop")).status == 404
            assert (await answer.request("POST", "/api/tools/servers/missing/retry")).status == 403
            assert (await full.request("PATCH", "/api/workers/settings", json={})).status == 403
            assert (await full.request("POST", "/api/tools/servers/missing/sign-in")).status == 403

            # Answer can handle single-shot approvals, questions, allow/refuse/stop, and rejecting bring_in.
            assert (await answer.request("POST", "/api/presence", json={"active": True})).status == 200
            assert (await answer.request("DELETE", "/api/devices/me/push")).status == 200
            assert (await answer.request("POST", "/api/approvals/missing", json={"decision": "approve"})).status == 404
            assert (await answer.request("POST", "/api/approvals/missing", json={"decision": "reject"})).status == 404
            assert (await answer.request("POST", "/api/questions/missing", json={"answer": "yes"})).status == 404
            assert (await answer.request("POST", f"/api/sessions/{session}/do", json={"do": "allow", "asks": "a1"})).status == 409
            # Without the engine binary in tests, DELETE .../checks passes rights and fails with 409.
            checks_stop = await answer.request("DELETE", f"/api/sessions/{session}/checks")
            assert checks_stop.status in (200, 409)
            assert (await answer.request("DELETE", f"/api/sessions/{session}/land")).status == 200

            for blocked_decision in ("approve_always", "approve_session", "approve_hook"):
                res = await answer.request("POST", "/api/approvals/missing", json={"decision": blocked_decision})
                assert res.status == 403, blocked_decision

            for blocked_step in ("always_allow", "land", "commit", "push", "go_on"):
                res = await answer.request(
                    "POST", f"/api/sessions/{session}/do", json={"do": blocked_step, "asks": "a1"}
                )
                assert res.status == 403, blocked_step

            # bring_in approve requires `all`, while reject is allowed for `answer`.
            assert (
                await answer.request("POST", "/api/agents/mcp/requests/req-bring-1", json={"decision": "approve"})
            ).status == 403
            assert (
                await answer.request("POST", "/api/agents/mcp/requests/req-bring-1", json={"decision": "reject"})
            ).status == 200

            for method, path, body in (
                ("POST", "/api/sessions", {}),
                ("POST", f"/api/env/show?session={session}", {"path": ".env", "name": "API_KEY"}),
                ("PUT", f"/api/files/save?session={session}", {"path": "note.txt", "text": "x"}),
                ("POST", f"/api/project/init?path={project}", None),
            ):
                assert (await answer.request(method, path, json=body)).status == 403, f"answer {method} {path}"
        finally:
            await look.leave()
            await answer.leave()
            await full.leave()


async def test_work_steps_do_enforces_rights() -> None:
    session = SessionSummary(
        id="s1",
        title="Work",
        workspace_path="/tmp",
        model_id="default",
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )
    steps = WorkSteps(agent=AsyncMock(), keeper=AsyncMock(), default_model_of=AsyncMock())
    with pytest.raises(TypeError):
        await steps.do(session, StepRequest(do="allow"))  # type: ignore[call-arg]
    for denied_rights, step in (
        (None, "allow"),
        ("look", "allow"),
        ("look", "refuse"),
        ("look", "stop"),
        ("answer", "always_allow"),
        ("answer", "land"),
    ):
        with pytest.raises(StepRefused, match=words.INSUFFICIENT_RIGHTS):
            await steps.do(session, StepRequest(do=step), rights=denied_rights)


async def test_dispatch_ws_client_event_gating() -> None:
    def make_agent() -> Any:
        agent = AsyncMock()
        # Match AgentRunner default so keeper.move_lock_reason is not an unawaited AsyncMock coroutine.
        agent.keeper = None
        agent.resolve_approval.return_value = ResolveOutcome("ok")
        agent.resolve_question.return_value = ResolveOutcome("ok")
        agent.cancel_steer.return_value = True
        return agent

    # Omitting rights fails loudly instead of defaulting to mac_only.
    agent = make_agent()
    with pytest.raises(TypeError):
        await dispatch_ws_client_event(session_id="s1", payload={"type": "ping"}, agent=agent, send_json=AsyncMock())  # type: ignore[call-arg]

    # Guest / None denies everything including ping.
    agent = make_agent()
    sent: list[dict[str, Any]] = []
    await dispatch_ws_client_event(session_id="s1", payload={"type": "ping"}, agent=agent, send_json=AsyncMock(side_effect=sent.append), rights=None)
    assert sent == [{"type": "error", "message": words.INSUFFICIENT_RIGHTS}]

    # Look allows only ping.
    for payload in (
        {"type": "approval_decision", "approval_id": "a1", "decision": "approve"},
        {"type": "question_answer", "question_id": "q1", "answer": "yes"},
        {"type": "stop_generation"},
        {"type": "send_message", "content": "hi"},
        {"type": "steer", "content": "hi"},
        {"type": "cancel_steer", "steer_id": "st1"},
        {"type": "load_model", "model_id": "m1"},
    ):
        agent = make_agent()
        sent = []
        await dispatch_ws_client_event(session_id="s1", payload=payload, agent=agent, send_json=AsyncMock(side_effect=sent.append), rights="look")
        assert sent == [{"type": "error", "message": words.INSUFFICIENT_RIGHTS}], payload
        assert not agent.mock_calls, payload

    # Answer allows single-shot approval, question, stop; blocks approve_always/approve_session and mutating events.
    agent = make_agent()
    sent = []
    for payload in (
        {"type": "ping"},
        {"type": "approval_decision", "approval_id": "a1", "decision": "approve"},
        {"type": "approval_decision", "approval_id": "a2", "decision": "reject"},
        {"type": "question_answer", "question_id": "q1", "answer": "ok"},
        {"type": "stop_generation"},
    ):
        await dispatch_ws_client_event(session_id="s1", payload=payload, agent=agent, send_json=AsyncMock(side_effect=sent.append), rights="answer")
    assert sent == [{"type": "pong"}]
    assert agent.resolve_approval.await_count == 2
    assert agent.resolve_question.await_count == 1
    assert agent.stop.await_count == 1

    for payload in (
        {"type": "approval_decision", "approval_id": "a1", "decision": "approve_always"},
        {"type": "approval_decision", "approval_id": "a1", "decision": "approve_session"},
        {"type": "send_message", "content": "hi"},
        {"type": "steer", "content": "hi"},
        {"type": "cancel_steer", "steer_id": "st1"},
        {"type": "load_model", "model_id": "m1"},
    ):
        agent = make_agent()
        sent = []
        await dispatch_ws_client_event(session_id="s1", payload=payload, agent=agent, send_json=AsyncMock(side_effect=sent.append), rights="answer")
        assert sent == [{"type": "error", "message": words.INSUFFICIENT_RIGHTS}], payload
        assert not agent.mock_calls, payload

    # All allows approve_always and send_message.
    agent = make_agent()
    sent = []
    await dispatch_ws_client_event(
        session_id="s1",
        payload={"type": "approval_decision", "approval_id": "a1", "decision": "approve_always"},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="all",
    )
    await dispatch_ws_client_event(
        session_id="s1",
        payload={"type": "send_message", "content": "hi"},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="all",
    )
    assert sent == []
    agent.resolve_approval.assert_awaited_once()
    agent.handle_user_message.assert_awaited_once()
