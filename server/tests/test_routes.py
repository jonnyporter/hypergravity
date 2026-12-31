"""Every way into the helper, including sockets, as seen from each side of the door."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from hypergravity_server import words
from hypergravity_server.before import WORDS
from hypergravity_server.callers import FROM_AN_AGENT, Callers
from hypergravity_server.config import decode_key, load_or_create_config
from hypergravity_server.main import create_app
from hypergravity_server.pairing import identity
from tests.phone import DoorPhone, Keys, Left
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient

# What a phone gets with a missing session, no body and no options. A 404 for that
# session, a missing argument (422) or no local engine (409) comes after admission.
_HERE = 403
_SESSION = "/api/sessions/{session_id}"
_ROUTES = {
    "GET /api/cloud/folders": 200,
    "POST /api/cloud/list": 422,
    "POST /api/cloud/push": 422,
    "POST /api/cloud/start": 422,
    "POST /api/cloud/send": 422,
    "POST /api/cloud/bring": 422,
    "GET /api/project/icon": 422,
    "POST /api/project/icon": 422,
    "GET /api/snippets": 200,
    "POST /api/snippets": 422,
    "GET /health": 200,
    "GET /api/doctor": _HERE,
    "POST /api/doctor": _HERE,
    "GET /api/storage": _HERE,
    "POST /api/storage": _HERE,
    "GET /api/diagnostics": 200,
    "GET /api/status": 200,
    "POST /api/sure": 422,
    "GET /api/screen/check": 200,
    "POST /api/screen/key": 422,
    "POST /api/screen/restore": _HERE,
    "GET /api/screen/{device}": _HERE,
    "PATCH /api/screen/{device}": _HERE,
    "WS /ws/screen": 4403,
    "GET /api/computer/active": _HERE,
    "POST /api/computer/stop": _HERE,
    "GET /api/computer/grants": _HERE,
    "GET /api/computer/learned": _HERE,
    "DELETE /api/computer/learned/{id}": _HERE,
    "POST /api/computer/revoke": _HERE,
    "POST /api/slingshot": _HERE,
    "DELETE /api/slingshot/{ticket}": _HERE,
    "GET /api/computer": 200,
    "PATCH /api/computer": 422,
    "POST /api/computer/permissions": _HERE,
    "GET /api/permissions": 200,
    "POST /api/permissions": _HERE,
    "GET /api/permissions/folders": _HERE,
    "POST /api/permissions/folders": _HERE,
    "GET /api/computer/apps": 503,
    "GET /api/sessions/{session_id}/computer": 404,
    "PATCH /api/sessions/{session_id}/computer": 404,
    "POST /api/sessions/{session_id}/computer/front": 403,
    "PUT /api/sessions/{session_id}/computer/allowed/{what}": 404,
    "DELETE /api/sessions/{session_id}/computer/allowed/{what:path}": 404,
    "GET /api/sessions/{session_id}/computer/picture": 404,
    "GET /api/sessions/{session_id}/computer/pictures/{name}": 404,
    "GET /api/settings": _HERE,
    "PATCH /api/settings": _HERE,
    "GET /api/updates/activity": _HERE,
    "GET /api/pairing": _HERE,
    "POST /api/pairing": _HERE,
    "DELETE /api/pairing": _HERE,
    "POST /api/pairing/rotate": _HERE,
    "GET /api/devices": _HERE,
    "GET /api/keys": 200,
    "PUT /api/keys": _HERE,
    "GET /api/devices/me": 200,
    "PUT /api/devices/me/push": 422,
    "DELETE /api/devices/me/push": 200,
    "PATCH /api/devices/{device_id}": _HERE,
    "DELETE /api/devices/{device_id}": _HERE,
    "POST /api/presence": 422,
    "POST /api/lmstudio/start": _HERE,
    "GET /api/models": 200,
    "GET /api/models/loading": 200,
    "POST /api/models/load": 422,
    "POST /api/models/load/cancel": 200,
    "POST /api/models/ready": 422,
    "POST /api/models/unload": 200,
    "GET /api/models/settings": 409,
    "PATCH /api/models/settings": _HERE,
    "POST /api/models/places": _HERE,
    "DELETE /api/models/places": _HERE,
    "POST /api/models/reveal": _HERE,
    "GET /api/models/suggested": 409,
    "GET /api/models/search": 409,
    "GET /api/models/downloads": 409,
    "POST /api/models/downloads": 422,
    "POST /api/models/helper": 422,
    "POST /api/models/downloads/{id}": 422,
    "POST /api/models/trash": 422,
    "GET /api/tools": 200,
    "GET /api/tools/mcp-app": 422,
    "POST /api/tools/mcp-app/call": 422,
    "PATCH /api/tools/web": 422,
    "POST /api/tools/web/secret": 422,
    "GET /api/tools/servers/{id}": 404,
    "POST /api/tools/servers": 422,
    "PATCH /api/tools/servers/{id}": 422,
    "DELETE /api/tools/servers/{id}": 404,
    "POST /api/tools/servers/{id}/stop": 404,
    "POST /api/tools/servers/{id}/retry": 404,
    "POST /api/tools/servers/{id}/secret": 422,
    "POST /api/tools/servers/{id}/sign-in": _HERE,
    "DELETE /api/tools/servers/{id}/sign-in": _HERE,
    "GET /api/tools/skills/{id}": 404,
    "PATCH /api/tools/skills/{id}": 422,
    "POST /api/tools/skill-folders": _HERE,
    "DELETE /api/tools/skill-folders": _HERE,
    "POST /api/tools/skills/{id}/reveal": _HERE,
    "GET /api/pending": 200,
    "GET /api/decisions": 200,
    "POST /api/approvals/{approval_id}": 422,
    "POST /api/questions/{question_id}": 422,
    "GET /api/agents": 200,
    "POST /api/agents/accounts": _HERE,
    "DELETE /api/agents/accounts/{id}": _HERE,
    "POST /api/agents/acp": _HERE,
    "DELETE /api/agents/acp/{id}": _HERE,
    "POST /api/agents/endpoints": _HERE,
    "PATCH /api/agents/endpoints/{id}": _HERE,
    "DELETE /api/agents/endpoints/{id}": _HERE,
    "POST /api/agents/endpoints/{id}/test": _HERE,
    "GET /api/agents/events": _HERE,
    "GET /api/agents/mcp": 200,
    "PATCH /api/agents/mcp": _HERE,
    "POST /api/agents/mcp/rotate": _HERE,
    "POST /api/agents/mcp/requests/{id}": 422,
    "POST /api/agents/{id}/sign-in": 422,
    "DELETE /api/agents/{id}/sign-in": 422,
    "GET /api/voices": 200,
    "PUT /api/voices/choice": 422,
    "POST /api/voices/download": 200,
    "DELETE /api/voices/download": 200,
    "DELETE /api/voices": 200,
    "GET /api/voices/{voice}/sample": 404,
    "POST /api/voices/speak": 422,
    "GET /api/workers": 200,
    "GET /api/workers/runs": 200,
    "PATCH /api/workers/settings": _HERE,
    "GET /api/glance": 200,
    "GET /api/widgets": 200,
    "PUT /api/widgets/{slot}": 422,
    "DELETE /api/widgets/{slot}": 404,
    "GET /api/night": 200,
    "GET /api/night/plan": 200,
    "POST /api/night/tasks": 422,
    "DELETE /api/night/tasks/{task_id}": 404,
    "POST /api/night/plan/reorder": 422,
    "PATCH /api/night/settings": _HERE,
    "POST /api/night/start": 422,
    "POST /api/night/pause": 409,
    "POST /api/night/stop": 409,
    "GET /api/night/report": 404,
    "POST /api/night/report/seen": 200,
    "GET /api/week": 200,
    "GET /api/week/items": 422,
    "GET /api/rules": 200,
    "POST /api/rules/pause-all": 422,
    "POST /api/rules/preview": 422,
    "GET /api/rules/suggestions": 200,
    "POST /api/rules/suggestions": _HERE,
    "POST /api/rules/suggestions/{suggestion_id}/accept": 422,
    "POST /api/rules/suggestions/{suggestion_id}/snooze": 404,
    "POST /api/rules/suggestions/{suggestion_id}/never": 404,
    "DELETE /api/rules/suggestions/{suggestion_id}": 404,
    "POST /api/rules": 422,
    "GET /api/rules/{rule_id}": 404,
    "PATCH /api/rules/{rule_id}": 422,
    "DELETE /api/rules/{rule_id}": 422,
    "POST /api/rules/{rule_id}/enable": 422,
    "POST /api/rules/{rule_id}/run": 422,
    "GET /api/rules/{rule_id}/runs": 404,
    "POST /api/rules/{rule_id}/steps/{step_run_id}/decide": 422,
    "POST /api/rules/{rule_id}/hook/rotate": _HERE,
    "GET /api/workspaces": 200,
    "GET /api/workspaces/suggested": 200,
    "GET /api/workspaces/starters": 422,
    "GET /api/projects": 200,
    "GET /api/projects/dictionary": 422,
    "GET /api/project": 422,
    "PATCH /api/project": 422,
    "GET /api/project/piece": 422,
    "GET /api/project/why-line": 422,
    "GET /api/project/merge-all": 422,
    "POST /api/project/merge-all": 422,
    "DELETE /api/project/merge-all": 422,
    "GET /api/project/requests": 422,
    "POST /api/requests/open": 422,
    "POST /api/project/issues/{number}/link-pr": 422,
    "GET /api/hosts": 200,
    "POST /api/hosts/{kind}/sign-in": _HERE,
    "DELETE /api/hosts/{kind}/sign-in": _HERE,
    "POST /api/hosts/{kind}/token": _HERE,
    "GET /api/project/issues": 422,
    "POST /api/project/issues": 422,
    "PATCH /api/project/issues/{number}": 422,
    "POST /api/project/publish": _HERE,
    "POST /api/project/clone": 422,
    "POST /api/project/init": _HERE,
    "GET /api/project/actions": 422,
    "POST /api/project/actions": _HERE,
    "POST /api/project/actions/{action_id}/run": 403,
    "GET /api/project/space": 422,
    "POST /api/project/space/clear": 403,
    "GET /api/project/checkpoints": 422,
    "POST /api/project/checkpoints": 422,
    "POST /api/project/checkpoints/{id}/preview": 422,
    "POST /api/project/checkpoints/{id}/restore": 422,
    "GET /api/running": 200,
    "POST /api/running/stop": 422,
    "POST /api/races": 422,
    "GET /api/races/{race_id}": 404,
    "POST /api/races/{race_id}/keep": 422,
    "POST /api/races/{race_id}/remove-loser": 422,
    "POST /api/groups/propose": 422,
    "POST /api/groups": 422,
    "GET /api/groups": 200,
    "GET /api/groups/{group_id}": 404,
    "PATCH /api/groups/{group_id}": 422,
    "POST /api/groups/{group_id}/start": 404,
    "POST /api/groups/{group_id}/land": 404,
    "GET /api/sessions": 200,
    "POST /api/sessions": 422,
    "GET /api/sessions/search": 200,
    "GET /api/imports": 200,
    "POST /api/imports/scan": _HERE,
    "POST /api/imports/{id}/continue": 404,
    "DELETE /api/imports/index": _HERE,
    "POST /api/sessions/import-phone": 422,
    f"GET {_SESSION}": 404,
    f"GET {_SESSION}/context": 404,
    f"POST {_SESSION}/context": 422,
    f"DELETE {_SESSION}": 404,
    f"POST {_SESSION}/undo-delete": 404,
    f"POST {_SESSION}/project": 404,
    f"PATCH {_SESSION}": 422,
    f"PATCH {_SESSION}/steers/{{steer_id}}": 422,
    f"POST {_SESSION}/undo-delete": 404,
    f"GET {_SESSION}/file": 422,
    f"GET {_SESSION}/changes": 404,
    f"GET {_SESSION}/page": 404,
    f"GET {_SESSION}/dictionary": 404,
    f"GET {_SESSION}/git": 404,
    f"POST {_SESSION}/git/commit": 404,
    f"POST {_SESSION}/side": 404,
    f"POST {_SESSION}/git/draft": 404,
    f"GET {_SESSION}/request": 404,
    f"POST {_SESSION}/request/{{action}}": 404,
    f"POST {_SESSION}/git/push": 404,
    f"GET {_SESSION}/git/incoming": 404,
    f"POST {_SESSION}/git/incoming": 404,
    f"POST {_SESSION}/git/bring-back": 404,
    f"POST {_SESSION}/git/branch": 404,
    f"POST {_SESSION}/git/pull-request": 404,
    f"POST {_SESSION}/steps/{{call_id}}/put-back": 404,
    f"GET {_SESSION}/restore": 404,
    f"POST {_SESSION}/restore": 404,
    f"POST {_SESSION}/rewind": 422,
    f"POST {_SESSION}/fork": 422,
    f"POST {_SESSION}/seen": 404,
    f"POST {_SESSION}/do": 404,
    f"GET {_SESSION}/agreed": 404,
    f"PATCH {_SESSION}/agreed": 404,
    f"POST {_SESSION}/comments": 404,
    f"PATCH {_SESSION}/comments/{{cid}}": 404,
    f"DELETE {_SESSION}/comments/{{cid}}": 404,
    f"POST {_SESSION}/parts/undo": 404,
    f"PATCH {_SESSION}/parts/include": 404,
    f"PUT {_SESSION}/fine": 404,
    f"POST {_SESSION}/review": 404,
    f"DELETE {_SESSION}/review": 404,
    f"GET {_SESSION}/asked": 404,
    f"POST {_SESSION}/asked": 404,
    f"DELETE {_SESSION}/asked": 404,
    f"POST {_SESSION}/asked/fine": 404,
    f"GET {_SESSION}/checks": 404,
    f"POST {_SESSION}/checks": 404,
    f"DELETE {_SESSION}/checks": 404,
    f"GET {_SESSION}/clash": 404,
    f"POST {_SESSION}/fix": 404,
    f"POST {_SESSION}/pull-requests": 404,
    f"POST {_SESSION}/push-all": 404,
    f"POST {_SESSION}/undo-merge": 404,
    f"POST {_SESSION}/land": 404,
    f"DELETE {_SESSION}/land": 404,
    f"POST {_SESSION}/clean-up": 404,
    f"GET {_SESSION}/setup": 404,
    f"POST {_SESSION}/setup/retry": 403,
    f"POST {_SESSION}/reset-care": 404,
    f"GET {_SESSION}/preview": 404,
    f"POST {_SESSION}/browser/result": _HERE,
    f"GET {_SESSION}/preview/proxy/{{port}}/{{path:path}}": 404,
    f"HEAD {_SESSION}/preview/proxy/{{port}}/{{path:path}}": 404,
    f"OPTIONS {_SESSION}/preview/proxy/{{port}}/{{path:path}}": 404,
    f"POST {_SESSION}/preview/proxy/{{port}}/{{path:path}}": 404,
    f"PUT {_SESSION}/preview/proxy/{{port}}/{{path:path}}": 404,
    f"PATCH {_SESSION}/preview/proxy/{{port}}/{{path:path}}": 404,
    f"DELETE {_SESSION}/preview/proxy/{{port}}/{{path:path}}": 404,
    "GET /api/simulators": (200, 503),
    "POST /api/simulators/boot": 422,
    "POST /api/simulators/{udid}/tap": 422,
    "POST /api/preview/sign-in": _HERE,
    f"GET {_SESSION}/proof": 404,
    f"POST {_SESSION}/proof": _HERE,
    f"GET {_SESSION}/proof/{{artifact_id}}": 404,
    f"POST {_SESSION}/messages": 422,
    f"POST {_SESSION}/outbox": 422,
    "GET /api/files/open": 422,
    "GET /api/files/raw": 422,
    "GET /api/files/table": 422,
    "GET /api/files/archive": 422,
    "GET /api/files/archive/entry": 422,
    "PUT /api/files/save": 422,
    "POST /api/files/new": 422,
    "POST /api/files/rename": 422,
    "POST /api/files/delete": 422,
    "POST /api/files/undo": 422,
    "GET /api/files/dropped": 422,
    "POST /api/files/dropped/{id}/back": 422,
    "DELETE /api/files/dropped/{id}": 422,
    "GET /api/files/names": 422,
    "GET /api/files/words": 422,
    "GET /api/files/folder": 422,
    "POST /api/given": 422,
    "GET /api/given/{id}": 404,
    "PUT /api/given/{id}": 404,
    "DELETE /api/given/{id}": 404,
    "GET /api/env": 422,
    "POST /api/env/show": 422,
    "POST /api/env/save": 422,
    "POST /api/env/paste": 422,
    "POST /api/env/make": 422,
    "GET /api/env/kept": 422,
    "POST /api/env/kept/{id}/back": 422,
    "POST /api/secrets/{id}": 422,
    "GET /api/places": 200,
    "GET /api/places/{place_id}": 404,
    "GET /api/places/{place_id}/sessions": _HERE,
    "POST /api/places/{place_id}/sessions": _HERE,
    "POST /api/places/mac": _HERE,
    "POST /api/places/ssh": _HERE,
    "POST /api/places/{place_id}/install": _HERE,
    "DELETE /api/places/{place_id}/helper": _HERE,
    "DELETE /api/places/{place_id}": _HERE,
    "POST /api/places/{place_id}/ports": 422,
    "DELETE /api/places/{place_id}/ports/{tunnel_id}": 404,
    "WS /ws/models/answer": 101,
    "WS /ws/places/tunnel/{port}": 4400,
    "GET /api/terminals": 403,
    "POST /api/agents/{id}/install": 403,
    "POST /api/agents/{id}/update": 403,
    "GET /api/agents/{id}/update": 403,
    "POST /api/agents/{id}/sign-in/terminal": _HERE,
    "POST /api/terminals": 403,
    "GET /api/terminals/{terminal_id}/log": 403,
    "POST /api/terminals/{terminal_id}/excerpt": 403,
    "DELETE /api/terminals/{terminal_id}": 403,
    "GET /api/guests": 200,
    "POST /api/guests": 422,
    "DELETE /api/guests/{guest_id}": 404,
    "POST /api/sessions/{session_id}/suggestions/{sid}": 422,
    "GET /api/guests/view": 403,
    "GET /api/guests/changes": 403,
    "POST /api/guests/suggest": 403,
    "WS /ws/guest": 4403,
    f"POST {_SESSION}/move": 422,
    f"POST {_SESSION}/move/reclaim": 404,
    "POST /api/places/move/receive": 422,
    "POST /api/places/move/finalize": 422,
    "POST /api/places/move/abort": 422,
    "WS /ws/sessions/{session_id}": 4404,
    "WS /ws/sessions/{session_id}/preview/proxy/{port}/{path:path}": 4404,
    "WS /ws/sessions/{session_id}/preview/stream": 4404,
    "WS /ws/terminal/{terminal_id}": 4403,
    "WS /ws/files": 101,
    "WS /ws/events": 101,
    # Last because taking itself off the list ends the connection.
    "DELETE /api/devices/me": None,
}
_TERMINAL_OFF = frozenset({
    "POST /api/agents/{id}/install",
    "POST /api/agents/{id}/update",
    "GET /api/agents/{id}/update",
    "GET /api/terminals",
    "POST /api/terminals",
    "GET /api/terminals/{terminal_id}/log",
    "POST /api/terminals/{terminal_id}/excerpt",
    "DELETE /api/terminals/{terminal_id}",
    "POST /api/project/actions/{action_id}/run",
    "POST /api/project/space/clear",
    "POST /api/sessions/{session_id}/setup/retry",
})

_GUEST_ROUTES = frozenset(
    {
        "GET /api/guests/view",
        "GET /api/guests/changes",
        "POST /api/guests/suggest",
        "WS /ws/guest",
    }
)


async def test_every_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HYPERGRAVITY_HANDS", str(tmp_path / "no-hands"))
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    callers = AsyncMock(spec=Callers)
    callers.problem.return_value = FROM_AN_AGENT
    listener = free_socket()
    port = listener.getsockname()[1]
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config, network=listener, callers=callers, lmstudio=models,
        enable_wormhole=False, enable_mdns=False,
    )
    actual = [f"{method} {route.path}" for route in app.routes for method in getattr(route, "methods", ["WS"])]
    assert sorted(actual) == sorted(_ROUTES)
    local = ("127.0.0.1", 50000)
    bearer = {"Authorization": f"Bearer {config.token}"}

    async def old_query(scope: Scope, receive: Receive, send: Send) -> None:
        # Supply the old query in memory. No URL or log ever gets the token.
        scope["query_string"] = urlencode({"token": config.token}).encode()
        await app(scope, receive, send)

    async with (
        asyncio.timeout(30),
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=local), base_url="http://mac") as program,
        httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as network,
    ):
        book = app.state.devices
        phone = await DoorPhone.connect(Keys(decode_key(book.public_key), decode_key(book.invite())), port)
        for route, expected in _ROUTES.items():
            method, pattern = route.split()
            path = re.sub(r"{\w+}", "missing", pattern)
            socket = method == "WS"
            upgrade = {"Upgrade": "websocket", "Connection": "Upgrade"} if socket else {}
            # Plain HTTP and upgrades on the network never reach FastAPI, even with the Mac's header.
            answer = await network.request("GET" if socket else method, path, headers=bearer | upgrade)
            greeting = path == "/health"
            assert answer.status_code == (200 if greeting else 426), route
            if method != "HEAD":
                assert answer.json() == (identity(config) if greeting else {"detail": WORDS}), route

            callers.problem.reset_mock()
            if route in _GUEST_ROUTES:
                if socket:
                    for target, headers in ((app, {}), (old_query, {}), (app, bearer)):
                        client = TestClient(target, client=local)
                        with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(path, headers=headers):
                            pytest.fail(route)
                        assert refused.value.code == 4403, route
                    with pytest.raises(Left, match="4403"):
                        await phone.websocket(path)
                else:
                    for headers in ({}, bearer):
                        reply = await program.request(method, path, headers=headers)
                        assert reply.status_code == 403, route
                        assert reply.json() == {"detail": words.GUEST_NO_ACCESS}, route
                    phone_reply = await phone.request(method, path)
                    assert phone_reply.status == 403, route
                    assert phone_reply.json() == {"detail": words.GUEST_NO_ACCESS}, route
                callers.problem.assert_not_awaited()
                continue
            if socket:
                for target, headers, code in ((app, {}, 4401), (old_query, {}, 4401), (app, bearer, 4403)):
                    client = TestClient(target, client=local)
                    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(path, headers=headers):
                        pytest.fail(route)
                    assert refused.value.code == code, route
                if expected == 101:
                    (await phone.websocket(path)).close()
                else:
                    with pytest.raises(Left, match=str(expected)):
                        await phone.websocket(path)
            else:
                nobody = await program.request(method, path)
                agent = await program.request(method, path, headers=bearer)
                if greeting:
                    assert nobody.json() == agent.json() == identity(config)
                    callers.problem.assert_not_awaited()
                    assert (await phone.get(path)).json() == identity(config)
                    continue
                assert nobody.status_code == 401, route
                assert agent.status_code == 403, route
                if method != "HEAD":
                    assert agent.json() == {"detail": FROM_AN_AGENT}, route
                if expected is None:
                    with pytest.raises(Left):
                        await phone.request(method, path)
                    assert not book.summary()
                else:
                    reply = await phone.request(method, path)
                    if isinstance(expected, tuple):
                        assert reply.status in expected, route
                    else:
                        assert reply.status == expected, route
                    if route in _TERMINAL_OFF:
                        assert reply.json() == {"detail": words.TERMINAL_NOT_ALLOWED}, route
                    elif expected == _HERE:
                        assert reply.json() == {"detail": words.MAC_ONLY}, route
            callers.problem.assert_awaited_once_with(*local)
        await phone.leave()
