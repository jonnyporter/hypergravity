"""Tests for Preview HTTP/WS routes, rights enforcement, Mac-app secret, scrubbing, and delete cleanup."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import uvicorn
import websockets.asyncio.client
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse

from hypergravity_server import words
from hypergravity_server.agent import ResolveOutcome
from hypergravity_server.config import get_config_path, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.main import (
    _purge_session,
    _remove_session_files,
    create_app,
    dispatch_ws_client_event,
)
from hypergravity_server.models import LastRun, SessionSummary
from hypergravity_server.preview import proof as proof_mod
from hypergravity_server.preview.api import MAC_APP_HEADER
from hypergravity_server.preview.browser_tools import BrowserUnavailableError, browser_commands
from hypergravity_server.preview.proxy import PORT_REFUSED
from hypergravity_server.preview.simulators import SimulatorService
from hypergravity_server.rights import route_scopes
from hypergravity_server.work import ProofRecord
from hypergravity_server.work_projects import Program
from tests.phone import DoorPhone, Keys, Left
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient

MAC_SECRET = "mac-app-ephemeral-secret-123456"
ENV_SECRET = "sk_live_preview_api_secret_987654"
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\r\n\x00\xff\xd9"
MP4_BYTES = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
SIM_UDID_1 = "11111111-1111-1111-1111-111111111111"
SIM_UDID_2 = "22222222-2222-2222-2222-222222222222"

_EXPECTED_PREVIEW_SCOPES: dict[str, str] = {
    "GET /api/sessions/{session_id}/preview": "look",
    "POST /api/sessions/{session_id}/browser/result": "mac_only",
    "GET /api/sessions/{session_id}/preview/proxy/{port}/{path:path}": "look",
    "HEAD /api/sessions/{session_id}/preview/proxy/{port}/{path:path}": "look",
    "OPTIONS /api/sessions/{session_id}/preview/proxy/{port}/{path:path}": "look",
    "POST /api/sessions/{session_id}/preview/proxy/{port}/{path:path}": "all",
    "PUT /api/sessions/{session_id}/preview/proxy/{port}/{path:path}": "all",
    "PATCH /api/sessions/{session_id}/preview/proxy/{port}/{path:path}": "all",
    "DELETE /api/sessions/{session_id}/preview/proxy/{port}/{path:path}": "all",
    "WS /ws/sessions/{session_id}/preview/proxy/{port}/{path:path}": "all",
    "WS /ws/sessions/{session_id}/preview/stream": "look",
    "GET /api/simulators": "look",
    "POST /api/simulators/boot": "all",
    "POST /api/simulators/{udid}/tap": "all",
    "POST /api/preview/sign-in": "mac_only",
    "GET /api/sessions/{session_id}/proof": "look",
    "POST /api/sessions/{session_id}/proof": "mac_only",
    "GET /api/sessions/{session_id}/proof/{artifact_id}": "look",
}


class FakeProjects:
    def __init__(self, programs: list[Program] | None = None) -> None:
        self.programs = list(programs or [])

    async def running(self, projects: list[str] | None = None) -> list[Program]:
        return list(self.programs)


def _program(project: str, port: int, session_id: str | None = None) -> Program:
    return Program(
        pid=4242,
        started_at="2026-12-26T00:00:00Z",
        seconds=12,
        name="vite",
        command="vite",
        folder=project,
        project=project,
        session=session_id,
        ports=[port],
        cpu=0.0,
        memory=1024,
        is_agent=False,
        is_left_over=False,
        runs_away=False,
    )


class FakeSimulatorService(SimulatorService):
    def __init__(
        self,
        *,
        accessible: bool = True,
        frame: bytes | None = JPEG_BYTES,
    ) -> None:
        self.calls: list[list[str]] = []
        self.dispatched: list[tuple[str, float | None, float | None, str | None]] = []
        self.accessible = accessible
        self.frame = frame
        self.screenshot_calls = 0
        self.devices: dict[str, list[dict[str, Any]]] = {
            "com.apple.CoreSimulator.SimRuntime.iOS-18-0": [
                {"udid": SIM_UDID_1, "name": "iPhone 16", "state": "Booted", "isAvailable": True},
                {"udid": SIM_UDID_2, "name": "iPhone 16 Pro", "state": "Shutdown", "isAvailable": True},
            ]
        }

        async def _run(argv: list[str], _timeout: float) -> tuple[int, str, str]:
            self.calls.append(argv)
            if argv[:4] == ["xcrun", "simctl", "list", "devices"]:
                return 0, json.dumps({"devices": self.devices}), ""
            if argv[:3] == ["xcrun", "simctl", "boot"]:
                udid = argv[3]
                for entries in self.devices.values():
                    for item in entries:
                        if item["udid"] == udid:
                            item["state"] = "Booted"
                return 0, "", ""
            return 1, "", "unexpected command"

        async def _dispatch(
            sim: Any, x: float | None, y: float | None, text: str | None
        ) -> None:
            self.dispatched.append((sim.udid, x, y, text))

        super().__init__(
            run_cmd=_run,
            accessibility_check=lambda: self.accessible,
            dispatch=_dispatch,
        )

    async def screenshot(self, udid: str) -> bytes | None:
        self.screenshot_calls += 1
        return self.frame


@asynccontextmanager
async def _upstream_app() -> AsyncIterator[int]:
    app = FastAPI()

    @app.api_route("/hello", methods=["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"])
    async def hello(request: Request) -> JSONResponse:
        body = (await request.body()).decode("utf-8", errors="replace")
        return JSONResponse({"method": request.method, "body": body})

    @app.websocket("/ws")
    async def echo(websocket: WebSocket) -> None:
        await websocket.accept()
        while True:
            msg = await websocket.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("text") is not None:
                await websocket.send_text(f"echo:{msg['text']}")
            elif msg.get("bytes") is not None:
                await websocket.send_bytes(b"bin:" + msg["bytes"])

    listener = free_socket()
    port = int(listener.getsockname()[1])
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="critical",
            access_log=False,
            ws="websockets",
        )
    )
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        while not server.started:
            if task.done():
                await task
            await asyncio.sleep(0.01)
        yield port
    finally:
        server.should_exit = True
        await task


@asynccontextmanager
async def _helper(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    mac_app_secret: str | None = MAC_SECRET,
    simulators: FakeSimulatorService | None = None,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, int, str]]:
    db_path = tmp_path / "db.sqlite"
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("HYPERGRAVITY_DB", str(db_path))
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    config = load_or_create_config(cfg_path)
    config.default_workspace = str(tmp_path)
    listener = free_socket()
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    sim_service = simulators or FakeSimulatorService()
    app = create_app(
        config=config,
        db=Database(db_path),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=False,
        network=listener,
        mac_app_secret=mac_app_secret,
        simulators=sim_service,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://mac",
            headers={"Authorization": f"Bearer {config.token}"},
        ) as mac:
            yield app, mac, listener.getsockname()[1], config.token


async def _pair(mac: httpx.AsyncClient, port: int, rights: str) -> DoorPhone:
    answer = await mac.post("/api/pairing", json={"kind": "phone", "rights": rights})
    assert answer.status_code == 200, answer.text
    keys = Keys.from_code(answer.json()["pairing_uri"])
    return await DoorPhone.connect(keys, port)


async def _create_session(mac: httpx.AsyncClient, workspace: Path) -> str:
    workspace.mkdir(parents=True, exist_ok=True)
    res = await mac.post("/api/sessions", json={"workspace_path": str(workspace), "model_id": "m"})
    assert res.status_code == 200, res.text
    return str(res.json()["id"])


def _multipart_upload(
    *,
    kind: str,
    file_bytes: bytes,
    filename: str = "proof.jpg",
    content_type: str = "image/jpeg",
    tree: str | None = None,
    had_sign_in: str | None = None,
) -> tuple[bytes, dict[str, str]]:
    boundary = "hg-proof-boundary-42"
    parts: list[bytes] = []

    def add_field(name: str, value: str) -> None:
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )

    add_field("kind", kind)
    if tree is not None:
        add_field("tree", tree)
    if had_sign_in is not None:
        add_field("had_sign_in", had_sign_in)
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def _jpeg_data_url(data: bytes = JPEG_BYTES) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


def _mp4_data_url(data: bytes = MP4_BYTES) -> str:
    return "data:video/mp4;base64," + base64.b64encode(data).decode("ascii")


async def test_preview_routes_declare_expected_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _helper(tmp_path, monkeypatch) as (app, _, _, _):
        actual: dict[str, str] = {}
        for route in app.routes:
            scopes = route_scopes(route)
            for method in getattr(route, "methods", ["WS"]):
                label = f"{method} {route.path}"
                if label in _EXPECTED_PREVIEW_SCOPES:
                    assert scopes == [_EXPECTED_PREVIEW_SCOPES[label]], label
                    actual[label] = scopes[0]
        assert actual == _EXPECTED_PREVIEW_SCOPES


async def test_mac_app_secret_required_and_not_written_to_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()

    # Absent on server (Terminal launch) -> all three MacApp routes fail closed with 403.
    async with _helper(tmp_path, monkeypatch, mac_app_secret=None) as (app, mac, port, _):
        sid = await _create_session(mac, project)
        phone = await _pair(mac, port, "all")
        try:
            for path, payload in (
                (
                    "/api/preview/sign-in",
                    {"project": str(project), "session_id": sid, "origin": "https://example.com", "active": True},
                ),
                (
                    f"/api/sessions/{sid}/browser/result",
                    {"request_id": "br_missing", "ok": True, "payload": "ok"},
                ),
                (
                    f"/api/sessions/{sid}/proof",
                    {"kind": "before", "data_url": _jpeg_data_url(), "had_sign_in": False},
                ),
            ):
                res = await mac.post(path, json=payload)
                assert res.status_code == 403, path
                assert res.headers.get("cache-control") == "no-store"
                with_header = await mac.post(path, json=payload, headers={MAC_APP_HEADER: MAC_SECRET})
                assert with_header.status_code == 403, path
                phone_res = await phone.request("POST", path, json=payload)
                assert phone_res.status == 403, path
        finally:
            await phone.leave()

    # Configured secret: missing/wrong/duplicate fail with 403, phone fails even with header.
    async with _helper(tmp_path, monkeypatch, mac_app_secret=MAC_SECRET) as (app, mac, port, _):
        sid = await _create_session(mac, project)
        phone = await _pair(mac, port, "all")
        try:
            cfg_path = get_config_path()
            if cfg_path.exists():
                assert MAC_SECRET not in cfg_path.read_text(encoding="utf-8")

            sign_in_body = {
                "project": str(project),
                "session_id": sid,
                "origin": "https://example.com",
                "active": True,
            }
            assert (await mac.post("/api/preview/sign-in", json=sign_in_body)).status_code == 403
            assert (
                await mac.post(
                    "/api/preview/sign-in",
                    json=sign_in_body,
                    headers={MAC_APP_HEADER: "wrong"},
                )
            ).status_code == 403
            assert (
                await mac.post(
                    "/api/preview/sign-in",
                    json=sign_in_body,
                    headers=[(MAC_APP_HEADER, MAC_SECRET), (MAC_APP_HEADER, MAC_SECRET)],
                )
            ).status_code == 403
            phone_stream = await phone.start(
                "POST",
                "/api/preview/sign-in",
                body=json.dumps(sign_in_body).encode("utf-8"),
                headers={"content-type": "application/json", MAC_APP_HEADER: MAC_SECRET},
            )
            phone_status, _ = await phone_stream.head()
            assert phone_status == 403

            ok_res = await mac.post(
                "/api/preview/sign-in",
                json=sign_in_body,
                headers={MAC_APP_HEADER: MAC_SECRET},
            )
            assert ok_res.status_code == 200
            assert ok_res.headers.get("cache-control") == "no-store"
            assert ok_res.json()["origins"] == ["https://example.com"]
            missing_req = await mac.post(
                f"/api/sessions/{sid}/browser/result",
                json={"request_id": "br_missing", "ok": True, "payload": "ok"},
                headers={MAC_APP_HEADER: MAC_SECRET},
            )
            assert missing_req.status_code == 404
        finally:
            await phone.leave()


async def test_proxy_rights_and_look_only_phone_blocked_on_proxy_ws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "web").resolve()
    project.mkdir()
    async with _upstream_app() as upstream_port, _helper(tmp_path, monkeypatch) as (app, mac, port, token):
        sid = await _create_session(mac, project)
        other_sid = await _create_session(mac, project)
        helper_port = app.state.config.port
        app.state.work.projects = FakeProjects(
            [
                _program(str(project), upstream_port, sid),
                _program(str(project), helper_port, sid),
            ]
        )
        look_phone = await _pair(mac, port, "look")
        answer_phone = await _pair(mac, port, "answer")
        all_phone = await _pair(mac, port, "all")
        try:
            # GET /preview excludes the helper port and works for look-only phones.
            preview_reply = await look_phone.get(f"/api/sessions/{sid}/preview")
            assert preview_reply.status == 200
            assert preview_reply.json() == {
                "port": upstream_port,
                "url": f"http://127.0.0.1:{upstream_port}",
                "project_ports": [upstream_port],
                "allowed_origins": [],
                "simulator_udid": None,
                "has_mac_view": False,
            }

            # look-only phone can read over GET/HEAD/OPTIONS, cannot mutate or open proxy WS.
            assert (
                await look_phone.request(
                    "GET", f"/api/sessions/{sid}/preview/proxy/{upstream_port}/hello"
                )
            ).status == 200
            assert (
                await look_phone.request(
                    "HEAD", f"/api/sessions/{sid}/preview/proxy/{upstream_port}/hello"
                )
            ).status == 200
            assert (
                await look_phone.request(
                    "OPTIONS", f"/api/sessions/{sid}/preview/proxy/{upstream_port}/hello"
                )
            ).status == 200
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                denied = await look_phone.request(
                    method, f"/api/sessions/{sid}/preview/proxy/{upstream_port}/hello"
                )
                assert denied.status == 403, method

            with pytest.raises(Left, match="4403"):
                await look_phone.websocket(f"/ws/sessions/{sid}/preview/proxy/{upstream_port}/ws")
            with pytest.raises(Left, match="4403"):
                await answer_phone.websocket(f"/ws/sessions/{sid}/preview/proxy/{upstream_port}/ws")

            # all phone can POST and exchange text + binary frames over WS proxy.
            posted = await all_phone.request(
                "POST",
                f"/api/sessions/{sid}/preview/proxy/{upstream_port}/hello",
                body=b"ping",
            )
            assert posted.status == 200
            assert posted.json() == {"method": "POST", "body": "ping"}

            ws = await all_phone.websocket(f"/ws/sessions/{sid}/preview/proxy/{upstream_port}/ws")
            await ws.write(b"hi", b"M", b"T")
            kind, data = await ws.next()
            assert (kind, data) == (b"T", b"echo:hi")
            await ws.write(b"\x01\x02", b"B", b"F")
            kind, data = await ws.next()
            assert (kind, data) == (b"F", b"bin:\x01\x02")
            ws.close()

            # Non-project ports, helper port, external MCP port, invalid ports, and traversal are refused with 403.
            assert (
                await all_phone.get(f"/api/sessions/{sid}/preview/proxy/{helper_port}/health")
            ).status == 403
            with pytest.raises(Left, match="4403"):
                await all_phone.websocket(f"/ws/sessions/{sid}/preview/proxy/{helper_port}/ws")
            assert (
                await all_phone.get(f"/api/sessions/{other_sid}/preview/proxy/{upstream_port}/hello")
            ).status == 403
            bad_port = await all_phone.get(f"/api/sessions/{sid}/preview/proxy/abc/hello")
            assert bad_port.status == 403 and bad_port.json()["detail"] == PORT_REFUSED
            assert (
                await all_phone.get(
                    f"/api/sessions/{sid}/preview/proxy/{upstream_port}/%2e%2e/secret"
                )
            ).status == 403

            # External MCP listener port exposed via status()["port"] is excluded and refused.
            class _FakeExternalMcp:
                def status(self) -> dict[str, Any]:
                    return {"enabled": True, "port": upstream_port}

            orig_external_mcp = app.state.work.external_mcp
            app.state.work.external_mcp = _FakeExternalMcp()
            try:
                mcp_preview = await look_phone.get(f"/api/sessions/{sid}/preview")
                assert mcp_preview.status == 200
                assert mcp_preview.json()["project_ports"] == []
                assert (
                    await all_phone.get(f"/api/sessions/{sid}/preview/proxy/{upstream_port}/hello")
                ).status == 403
                with pytest.raises(Left, match="4403"):
                    await all_phone.websocket(f"/ws/sessions/{sid}/preview/proxy/{upstream_port}/ws")
            finally:
                app.state.work.external_mcp = orig_external_mcp
        finally:
            await look_phone.leave()
            await answer_phone.leave()
            await all_phone.leave()


async def test_browser_result_checks_session_and_scrubs_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    (project / ".env").write_text(f"API_KEY={ENV_SECRET}\n", encoding="utf-8")

    async with _helper(tmp_path, monkeypatch) as (app, mac, _, _):
        s1 = await _create_session(mac, project)
        s2 = await _create_session(mac, project)
        assert not app.state.agent.nets.knows(s1)

        class _MacSocket:
            def __init__(self) -> None:
                self.scope: dict[str, Any] = {}
                self.events: list[dict[str, Any]] = []

            async def send_json(self, event: dict[str, Any]) -> None:
                self.events.append(event)

        ws = _MacSocket()
        hub = app.state.work.browser_commands
        hub.attach(s1, ws)
        try:
            send_task = asyncio.create_task(hub.send(s1, "browser_look", {}))
            for _ in range(50):
                if ws.events:
                    break
                await asyncio.sleep(0.01)
            request_id = ws.events[0]["request_id"]

            # Wrong session cannot resolve s1's request_id.
            wrong = await mac.post(
                f"/api/sessions/{s2}/browser/result",
                json={"request_id": request_id, "ok": True, "payload": "nope"},
                headers={MAC_APP_HEADER: MAC_SECRET},
            )
            assert wrong.status_code == 404

            payload = {
                "url": "http://127.0.0.1:5173",
                "id": ENV_SECRET,
                "type": ENV_SECRET,
                "dom": f"<div>{ENV_SECRET}</div>",
                "console": [f"leaked {ENV_SECRET}"],
                "headers": {
                    "Authorization": f"Bearer {ENV_SECRET}",
                    "Cookie": "sid=abc",
                    "Set-Cookie": "sid=xyz",
                    "X-Debug": ENV_SECRET,
                },
                f"key-{ENV_SECRET}": "value",
            }
            res = await mac.post(
                f"/api/sessions/{s1}/browser/result",
                json={"request_id": request_id, "ok": True, "payload": payload},
                headers={MAC_APP_HEADER: MAC_SECRET},
            )
            assert res.status_code == 200
            assert res.headers.get("cache-control") == "no-store"
            assert app.state.agent.nets.knows(s1)

            ok, resolved = await send_task
            assert ok is True
            dumped = json.dumps(resolved)
            assert ENV_SECRET not in dumped
            assert "Authorization" not in dumped
            assert "Set-Cookie" not in dumped
            assert "Cookie" not in dumped
            assert "sid=abc" not in dumped
        finally:
            hub.detach(s1, ws)


async def test_dispatch_ws_preview_events_pins_and_allow_site(tmp_path: Path) -> None:
    def _mock_agent() -> Any:
        agent = AsyncMock()
        agent.keeper = None
        agent.resolve_approval.return_value = ResolveOutcome("ok")
        return agent

    # Phone/guest cannot attach or detach Preview even with rights="all".
    class _ScopeSocket:
        def __init__(self, scope: dict[str, Any]) -> None:
            self.scope = scope
            self.events: list[dict[str, Any]] = []

        async def send_json(self, event: dict[str, Any]) -> None:
            self.events.append(event)

    agent = _mock_agent()
    sent: list[dict[str, Any]] = []
    phone_ws = _ScopeSocket({"phone": "dev-1"})
    await dispatch_ws_client_event(
        session_id="s-preview-ws",
        payload={"type": "preview_attached"},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="all",
        websocket=phone_ws,
        is_phone=True,
    )
    assert sent == [{"type": "error", "message": words.MAC_ONLY}]
    assert not browser_commands.has_mac_view("s-preview-ws")

    sent.clear()
    await dispatch_ws_client_event(
        session_id="s-preview-ws",
        payload={"type": "preview_attached"},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="mac_only",
        websocket=phone_ws,
        is_phone=False,
    )
    assert sent == [{"type": "error", "message": words.MAC_ONLY}]
    assert not browser_commands.has_mac_view("s-preview-ws")

    # Mac socket attaches and detaches cleanly, cancelling pending futures on detach.
    sent.clear()
    mac_ws = _ScopeSocket({})
    await dispatch_ws_client_event(
        session_id="s-preview-ws",
        payload={"type": "preview_attached"},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="mac_only",
        websocket=mac_ws,
        is_phone=False,
    )
    assert sent == []
    assert browser_commands.has_mac_view("s-preview-ws")

    pending_rpc = asyncio.create_task(
        browser_commands.send("s-preview-ws", "browser_look", {})
    )
    for _ in range(50):
        if mac_ws.events:
            break
        await asyncio.sleep(0.01)
    assert mac_ws.events and mac_ws.events[0]["type"] == "browser_command"

    await dispatch_ws_client_event(
        session_id="s-preview-ws",
        payload={"type": "preview_detached"},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="mac_only",
        websocket=mac_ws,
        is_phone=False,
    )
    assert not browser_commands.has_mac_view("s-preview-ws")
    with pytest.raises(BrowserUnavailableError):
        await asyncio.wait_for(pending_rpc, timeout=2.0)

    # send_message and steer pass pins through and reject non-list pins.
    pin = {"id": "pin_1", "kind": "dom", "label": "Save button"}
    await dispatch_ws_client_event(
        session_id="s-preview-ws",
        payload={"type": "send_message", "content": "Fix", "pins": [pin]},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="all",
    )
    agent.handle_user_message.assert_awaited_once_with("s-preview-ws", "Fix", [], pins=[pin])
    await dispatch_ws_client_event(
        session_id="s-preview-ws",
        payload={"type": "steer", "content": "Wait", "mode": "queue", "pins": [pin]},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="all",
    )
    agent.handle_steer.assert_awaited_once_with(
        "s-preview-ws", "Wait", mode="queue", images=[], pins=[pin]
    )
    sent.clear()
    await dispatch_ws_client_event(
        session_id="s-preview-ws",
        payload={"type": "send_message", "content": "Fix", "pins": "bad"},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="all",
    )
    assert sent and sent[0]["type"] == "error"

    # allow_site requires `all`, denied for `look` and `answer`.
    for denied in ("look", "answer"):
        sent.clear()
        agent.resolve_approval.reset_mock()
        await dispatch_ws_client_event(
            session_id="s-preview-ws",
            payload={"type": "approval_decision", "approval_id": "a1", "decision": "allow_site"},
            agent=agent,
            send_json=AsyncMock(side_effect=sent.append),
            rights=denied,
        )
        assert sent == [{"type": "error", "message": words.INSUFFICIENT_RIGHTS}]
        agent.resolve_approval.assert_not_awaited()

    sent.clear()
    await dispatch_ws_client_event(
        session_id="s-preview-ws",
        payload={"type": "approval_decision", "approval_id": "a1", "decision": "allow_site"},
        agent=agent,
        send_json=AsyncMock(side_effect=sent.append),
        rights="all",
    )
    assert sent == []
    agent.resolve_approval.assert_awaited_once_with(
        "a1", "allow_site", expected_session_id="s-preview-ws"
    )


async def test_session_websocket_disconnect_cancels_pending_browser_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    async with _helper(tmp_path, monkeypatch) as (app, mac, _, token):
        sid = await _create_session(mac, project)
        listener = free_socket()
        ws_port = int(listener.getsockname()[1])
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=ws_port,
                log_level="critical",
                access_log=False,
                lifespan="off",
                ws="websockets",
            )
        )
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        serve_task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if serve_task.done():
                    await serve_task
                await asyncio.sleep(0.01)
            async with websockets.asyncio.client.connect(
                f"ws://127.0.0.1:{ws_port}/ws/sessions/{sid}",
                additional_headers={"Authorization": f"Bearer {token}"},
            ) as ws:
                await ws.send(json.dumps({"type": "preview_attached"}))
                await ws.send(json.dumps({"type": "ping"}))
                assert json.loads(await ws.recv()) == {"type": "pong"}
                assert app.state.work.browser_commands.has_mac_view(sid)
                rpc_task = asyncio.create_task(
                    app.state.work.browser_commands.send(sid, "browser_look", {})
                )
                cmd = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
                assert cmd["type"] == "browser_command"
            with pytest.raises(BrowserUnavailableError):
                await asyncio.wait_for(rpc_task, timeout=2.0)
            for _ in range(50):
                if not app.state.work.browser_commands.has_mac_view(sid):
                    break
                await asyncio.sleep(0.01)
            assert not app.state.work.browser_commands.has_mac_view(sid)
        finally:
            server.should_exit = True
            await serve_task


async def test_simulators_routes_and_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    sims = FakeSimulatorService()
    async with _helper(tmp_path, monkeypatch, simulators=sims) as (app, mac, port, _):
        sid = await _create_session(mac, project)
        other_sid = await _create_session(mac, project)
        look_phone = await _pair(mac, port, "look")
        all_phone = await _pair(mac, port, "all")
        try:
            listed = await look_phone.get("/api/simulators")
            assert listed.status == 200
            assert len(listed.json()["simulators"]) == 2

            # look-only phone cannot boot or tap.
            assert (await look_phone.request("POST", "/api/simulators/boot", json={})).status == 403
            assert (
                await look_phone.request(
                    "POST", f"/api/simulators/{SIM_UDID_1}/tap", json={"x": 0.5, "y": 0.5}
                )
            ).status == 403

            # Boot reuses the free booted simulator and refuses a second without confirm_second.
            reused = await all_phone.request("POST", "/api/simulators/boot", json={})
            assert reused.status == 200
            assert reused.json()["reused"] is True
            assert reused.json()["simulator"]["udid"] == SIM_UDID_1

            conflict = await all_phone.request(
                "POST", "/api/simulators/boot", json={"udid": SIM_UDID_2}
            )
            assert conflict.status == 409

            booted_second = await all_phone.request(
                "POST", "/api/simulators/boot", json={"udid": SIM_UDID_2, "confirm_second": True}
            )
            assert booted_second.status == 200
            assert booted_second.json()["reused"] is False

            # Tap dispatches when accessible, returns 403 when Accessibility is missing.
            tapped = await all_phone.request(
                "POST",
                f"/api/simulators/{SIM_UDID_1}/tap",
                json={"x": 0.25, "y": 0.75, "text": "hi"},
            )
            assert tapped.status == 200
            assert sims.dispatched == [(SIM_UDID_1, 0.25, 0.75, "hi")]

            sims.accessible = False
            blocked = await all_phone.request(
                "POST", f"/api/simulators/{SIM_UDID_1}/tap", json={"x": 0.5, "y": 0.5}
            )
            assert blocked.status == 403

            # Stream works for look-only phone, sends JPEG frames, supports ping/pause, blocks other session's UDID.
            app.state.work.record_of(sid).simulator_udid = SIM_UDID_1
            ws = await look_phone.websocket(f"/ws/sessions/{sid}/preview/stream")
            kind, frame = await ws.next()
            assert (kind, frame) == (b"F", JPEG_BYTES)
            await ws.send_json({"type": "pause"})
            await ws.send_json({"type": "ping"})
            while True:
                msg_kind, payload = await ws.next()
                if msg_kind == b"T":
                    assert json.loads(payload) == {"type": "pong"}
                    break
            ws.close()

            with pytest.raises(Left, match="4403"):
                await look_phone.websocket(
                    f"/ws/sessions/{other_sid}/preview/stream?udid={SIM_UDID_1}"
                )
        finally:
            await look_phone.leave()
            await all_phone.leave()


async def test_sign_in_validation_and_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    other_project = (tmp_path / "other").resolve()
    other_project.mkdir()

    async with _helper(tmp_path, monkeypatch) as (app, mac, _, _):
        sid = await _create_session(mac, project)
        app.state.work.projects = FakeProjects([_program(str(project), 5173, sid)])
        headers = {MAC_APP_HEADER: MAC_SECRET}

        # Reject wildcards, paths, unknown loopback ports, mismatched project, and extra fields.
        for bad_payload, status in (
            ({"project": str(project), "origin": "https://*.example.com", "active": True}, 400),
            ({"project": str(project), "origin": "https://example.com/path", "active": True}, 400),
            ({"project": str(project), "origin": "http://127.0.0.1:9999", "active": True}, 400),
            ({"project": str(other_project), "session_id": sid, "origin": "https://example.com", "active": True}, 403),
            ({"project": str(project), "origin": "https://example.com", "active": True, "browser": "safari"}, 422),
            ({"project": str(project), "origin": "https://example.com", "active": True, "cookies": "a=b"}, 422),
        ):
            res = await mac.post("/api/preview/sign-in", json=bad_payload, headers=headers)
            assert res.status_code == status, bad_payload
            assert res.headers.get("cache-control") == "no-store"

        # Accept project loopback origin, then allow clearing it after server stops.
        ok = await mac.post(
            "/api/preview/sign-in",
            json={"project": str(project), "session_id": sid, "origin": "http://127.0.0.1:5173", "active": True},
            headers=headers,
        )
        assert ok.status_code == 200
        assert ok.headers.get("cache-control") == "no-store"
        assert await app.state.work.sign_ins.origins(str(project)) == ["http://127.0.0.1:5173"]

        app.state.work.projects = FakeProjects([])
        cleared = await mac.post(
            "/api/preview/sign-in",
            json={"project": str(project), "session_id": sid, "origin": "http://127.0.0.1:5173", "active": False},
            headers=headers,
        )
        assert cleared.status_code == 200
        assert await app.state.work.sign_ins.origins(str(project)) == []


async def test_folder_proof_tracks_edits_without_a_git_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    page = project / "index.html"
    page.write_text("before")
    async with _helper(tmp_path, monkeypatch) as (_, mac, _, _):
        sid = await _create_session(mac, project)
        path = f"/api/sessions/{sid}/proof"
        for kind, source in (("before", "preview"), ("after", "simulator")):
            page.write_text(kind)
            response = await mac.post(
                path,
                json={"kind": kind, "source": source, "tree": "", "data_url": _jpeg_data_url()},
                headers={MAC_APP_HEADER: MAC_SECRET},
            )
            assert response.status_code == 200
            assert response.json()[f"{kind}_tree"] == proof_mod.folder_tree_digest(project)
        assert not (await mac.get(path)).json()["is_stale"]
        page.write_text("new version")
        assert (await mac.get(path)).json()["is_stale"]


async def test_proof_upload_multipart_json_and_signed_in_phone_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()

    async with _helper(tmp_path, monkeypatch) as (app, mac, port, _):
        sid = await _create_session(mac, project)
        other_sid = await _create_session(mac, project)
        look_phone = await _pair(mac, port, "look")
        all_phone = await _pair(mac, port, "all")
        headers = {MAC_APP_HEADER: MAC_SECRET}
        try:
            # Empty proof returns an empty ProofSummary object rather than 404.
            empty = await look_phone.get(f"/api/sessions/{sid}/proof")
            assert empty.status == 200
            assert empty.json()["before_url"] is None

            # Upload before JPEG via JSON data_url and after JPEG via binary multipart.
            before_res = await mac.post(
                f"/api/sessions/{sid}/proof",
                json={"kind": "before", "tree": "t1", "data_url": _jpeg_data_url(), "had_sign_in": False},
                headers=headers,
            )
            assert before_res.status_code == 200
            assert before_res.headers.get("cache-control") == "no-store"
            before_url = before_res.json()["before_url"]

            mp_body, mp_headers = _multipart_upload(
                kind="after", file_bytes=JPEG_BYTES, tree="t2", had_sign_in="false"
            )
            after_res = await mac.post(
                f"/api/sessions/{sid}/proof",
                content=mp_body,
                headers={**headers, **mp_headers},
            )
            assert after_res.status_code == 200
            after_url = after_res.json()["after_url"]

            # Public proof bytes are served to look-only phone verbatim (including CRLF bytes).
            got = await look_phone.get(after_url)
            assert got.status == 200
            assert got.body == JPEG_BYTES
            assert got.headers.get("cache-control") == "no-store"

            # Cross-session artifact IDs and bad magic bytes are rejected.
            artifact_id = after_url.rsplit("/", 1)[1]
            assert (await mac.get(f"/api/sessions/{other_sid}/proof/{artifact_id}")).status_code == 404
            bad_magic = await mac.post(
                f"/api/sessions/{sid}/proof",
                json={"kind": "before", "data_url": _jpeg_data_url(b"not-a-jpeg"), "had_sign_in": False},
                headers=headers,
            )
            assert bad_magic.status_code == 400

            # Signed-in recording via JSON data_url: summary works on phone, bytes return 403 on phone.
            rec_res = await mac.post(
                f"/api/sessions/{sid}/proof",
                json={"kind": "recording", "tree": "t2", "data_url": _mp4_data_url(), "had_sign_in": True},
                headers=headers,
            )
            assert rec_res.status_code == 200
            rec_url = rec_res.json()["recording_url"]

            phone_summary = await look_phone.get(f"/api/sessions/{sid}/proof")
            assert phone_summary.status == 200
            assert phone_summary.json()["had_sign_in"] is True

            mac_bytes = await mac.get(rec_url)
            assert mac_bytes.status_code == 200 and mac_bytes.content == MP4_BYTES
            assert mac_bytes.headers.get("cache-control") == "no-store"

            for url in (before_url, after_url, rec_url):
                blocked = await all_phone.get(url)
                assert blocked.status == 403, url
                assert blocked.json() == {"detail": words.PROOF_MAC_ONLY}

            # Active persisted sign-in promotes had_sign_in even if client passes false.
            s2 = await _create_session(mac, project)
            await mac.post(
                "/api/preview/sign-in",
                json={"project": str(project), "origin": "https://app.example.com", "active": True},
                headers=headers,
            )
            promoted = await mac.post(
                f"/api/sessions/{s2}/proof",
                json={"kind": "before", "data_url": _jpeg_data_url(), "had_sign_in": False},
                headers=headers,
            )
            assert promoted.status_code == 200
            assert promoted.json()["had_sign_in"] is True
            assert (await all_phone.get(promoted.json()["before_url"])).status == 403

            # Shared proof_for helper returns the same summary; checks route matches when engine is present.
            session_obj = await app.state.db.get_session(sid)
            assert session_obj is not None
            direct_summary = await app.state.work.checker.proof_for(session_obj)
            assert direct_summary is not None and direct_summary.recording_url == rec_url
            if app.state.work._engine.is_there:
                checks = await mac.get(f"/api/sessions/{sid}/checks")
                assert checks.status_code == 200
                assert checks.json()["proof"]["recording_url"] == rec_url

            oversized = await mac.post(
                f"/api/sessions/{sid}/proof",
                json={"kind": "before", "data_url": _jpeg_data_url(), "had_sign_in": False},
                headers={**headers, "Content-Length": str(30 * 1024 * 1024)},
            )
            assert oversized.status_code == 413
        finally:
            await look_phone.leave()
            await all_phone.leave()


async def test_delete_session_removes_proof_and_blocks_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()

    async with _helper(tmp_path, monkeypatch) as (app, mac, _, _):
        s_keep = await _create_session(mac, project)
        s_del = await _create_session(mac, project)
        s_undo = await _create_session(mac, project)
        headers = {MAC_APP_HEADER: MAC_SECRET}

        for sid in (s_keep, s_del, s_undo):
            res = await mac.post(
                f"/api/sessions/{sid}/proof",
                json={"kind": "before", "data_url": _jpeg_data_url(), "had_sign_in": False},
                headers=headers,
            )
            assert res.status_code == 200

        root = proof_mod.proof_root()
        assert (root / s_keep).is_dir()
        assert (root / s_del).is_dir()
        assert (root / s_undo).is_dir()

        # Immediate delete removes only the deleted session's proof directory.
        deleted = await mac.delete(f"/api/sessions/{s_del}")
        assert deleted.status_code == 200
        assert not (root / s_del).exists()
        assert (root / s_keep).is_dir()

        # Soft-delete keeps proof files until purge runs.
        soft = await mac.delete(f"/api/sessions/{s_undo}?undo=true")
        assert soft.status_code == 200
        assert (root / s_undo).is_dir()
        if pending := app.state.pending_purges.pop(s_undo, None):
            pending.cancel()
        await _purge_session(app, s_undo, broadcast=False)
        assert not (root / s_undo).exists()

        # Traversal session IDs never touch sibling directories outside proof_root.
        victim = root.parent / "victim"
        victim.mkdir(parents=True, exist_ok=True)
        marker = victim / "keep.txt"
        marker.write_text("safe", encoding="utf-8")

        for bad_id in ("../victim", "..", "a/b", "a\\b"):
            fake = SessionSummary(
                id=bad_id,
                title="Bad",
                workspace_path=str(project),
                model_id="m",
                created_at="2026-12-26T00:00:00Z",
                updated_at="2026-12-26T00:00:00Z",
                last_run=LastRun(outcome="completed", ended_at="2026-12-26T00:00:00Z"),
            )
            await _remove_session_files(fake, app.state.agent)
            assert marker.exists() and marker.read_text(encoding="utf-8") == "safe"
            assert (root / s_keep).is_dir()

        # Malicious traversal row stored in DB is rejected by routing (%2F -> 404) without touching disk.
        db = app.state.db
        async with db._connect() as conn:
            await conn.execute(
                """
                INSERT INTO sessions (id, title, workspace_path, model_id, auto_approve, created_at, updated_at)
                VALUES (?, 'Bad', ?, 'm', 0, '2026-12-26T00:00:00Z', '2026-12-26T00:00:00Z')
                """,
                ("../victim", str(project)),
            )
            await conn.commit()
        escaped = await mac.delete("/api/sessions/..%2Fvictim")
        assert escaped.status_code == 404
        assert await db.get_session("../victim") is not None
        assert marker.exists() and marker.read_text(encoding="utf-8") == "safe"
        assert (root / s_keep).is_dir()

        # Also test ProofRecord staleness isn't accidentally broken by cleanup.
        rec = app.state.work.record_of(s_keep)
        assert isinstance(rec.proof, ProofRecord)


async def test_boot_respects_work_record_simulator_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    sims = FakeSimulatorService()
    async with _helper(tmp_path, monkeypatch, simulators=sims) as (app, mac, _, _):
        s1 = await _create_session(mac, project)
        # Set simulator_udid on work.records after startup without calling sim_service.claim.
        app.state.work.record_of(s1).simulator_udid = SIM_UDID_1

        listed = await mac.get("/api/simulators")
        assert listed.status_code == 200
        sim1 = next(s for s in listed.json()["simulators"] if s["udid"] == SIM_UDID_1)
        assert sim1["in_use_by_session"] == s1 and sim1["is_free"] is False

        owned_conflict = await mac.post("/api/simulators/boot", json={"udid": SIM_UDID_1})
        assert owned_conflict.status_code == 409

        # Booting without a UDID skips s1's simulator and boots the shutdown one.
        booted_other = await mac.post("/api/simulators/boot", json={})
        assert booted_other.status_code == 200
        assert booted_other.json()["reused"] is False
        assert booted_other.json()["simulator"]["udid"] == SIM_UDID_2


async def test_browser_result_bounds_size_and_nesting_depth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    async with _helper(tmp_path, monkeypatch) as (app, mac, _, _):
        sid = await _create_session(mac, project)
        headers = {MAC_APP_HEADER: MAC_SECRET}

        # Deeply nested JSON array fails with 400 instead of RecursionError (500).
        deep_payload = ("[" * 1200) + "1" + ("]" * 1200)
        deep_raw = f'{{"request_id":"br_deep","ok":true,"payload":{deep_payload}}}'
        deep_res = await mac.post(
            f"/api/sessions/{sid}/browser/result",
            content=deep_raw.encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
        )
        assert deep_res.status_code == 400
        assert deep_res.headers.get("cache-control") == "no-store"

        # Moderate nesting beyond the 32-level cap also fails with 400.
        nested: Any = "leaf"
        for _ in range(40):
            nested = {"n": nested}
        mod_deep_res = await mac.post(
            f"/api/sessions/{sid}/browser/result",
            json={"request_id": "br_deep_mod", "ok": True, "payload": nested},
            headers=headers,
        )
        assert mod_deep_res.status_code == 400
        assert mod_deep_res.headers.get("cache-control") == "no-store"

        # Oversized body fails with 413 and no-store.
        big_res = await mac.post(
            f"/api/sessions/{sid}/browser/result",
            json={"request_id": "br_big", "ok": True, "payload": "x"},
            headers={**headers, "Content-Length": str(3 * 1024 * 1024)},
        )
        assert big_res.status_code == 413
        assert big_res.headers.get("cache-control") == "no-store"


async def test_multipart_proof_edge_cases_and_before_staleness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    async with _helper(tmp_path, monkeypatch) as (app, mac, _, _):
        sid = await _create_session(mac, project)
        headers = {MAC_APP_HEADER: MAC_SECRET}

        # (a) Truncated multipart missing closing `--boundary--` returns 400.
        boundary = "hg-trunc"
        truncated = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="kind"\r\n\r\nafter\r\n'
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="a.jpg"\r\n\r\n'
        ).encode("utf-8") + JPEG_BYTES + b"\r\n"
        trunc_res = await mac.post(
            f"/api/sessions/{sid}/proof",
            content=truncated,
            headers={**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        assert trunc_res.status_code == 400
        assert trunc_res.headers.get("cache-control") == "no-store"

        # (b) Non-ASCII base64 part returns 400 instead of 500.
        bad_b64 = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="kind"\r\n\r\nbefore\r\n'
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="a.jpg"\r\n'
            "Content-Transfer-Encoding: base64\r\n\r\n"
        ).encode("utf-8") + b"\xff\xfe\r\n" + f"--{boundary}--\r\n".encode("utf-8")
        bad_b64_res = await mac.post(
            f"/api/sessions/{sid}/proof",
            content=bad_b64,
            headers={**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        assert bad_b64_res.status_code == 400
        assert bad_b64_res.headers.get("cache-control") == "no-store"

        # (c) Blank data_url beside a valid file upload is ignored instead of failing.
        with_blank_url = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="kind"\r\n\r\nafter\r\n'
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="tree"\r\n\r\nt1\r\n'
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="data_url"\r\n\r\n\r\n'
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="a.jpg"\r\n\r\n'
        ).encode("utf-8") + JPEG_BYTES + f"\r\n--{boundary}--\r\n".encode("utf-8")
        blank_res = await mac.post(
            f"/api/sessions/{sid}/proof",
            content=with_blank_url,
            headers={**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        assert blank_res.status_code == 200

        # Uploading `before` against an already-stale `after` keeps `is_stale: true`.
        before_res = await mac.post(
            f"/api/sessions/{sid}/proof",
            json={"kind": "before", "tree": "t2", "data_url": _jpeg_data_url(), "had_sign_in": False},
            headers=headers,
        )
        assert before_res.status_code == 200
        assert before_res.json()["is_stale"] is True


async def test_proof_upload_race_with_delete_leaves_no_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    async with _helper(tmp_path, monkeypatch) as (app, mac, _, _):
        sid = await _create_session(mac, project)
        orig_has_active = app.state.work.sign_ins.has_active

        async def _delete_mid_upload(proj: str) -> bool:
            await mac.delete(f"/api/sessions/{sid}")
            # Recreate the proof dir as a save_artifact call finishing after delete would.
            (proof_mod.proof_root() / sid).mkdir(parents=True, exist_ok=True)
            return await orig_has_active(proj)

        monkeypatch.setattr(app.state.work.sign_ins, "has_active", _delete_mid_upload)
        res = await mac.post(
            f"/api/sessions/{sid}/proof",
            json={"kind": "before", "data_url": _jpeg_data_url(), "had_sign_in": False},
            headers={MAC_APP_HEADER: MAC_SECRET},
        )
        assert res.status_code == 404
        assert not (proof_mod.proof_root() / sid).exists()


async def test_stream_stops_when_session_is_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = (tmp_path / "app").resolve()
    project.mkdir()
    sims = FakeSimulatorService()
    async with _helper(tmp_path, monkeypatch, simulators=sims) as (app, mac, port, _):
        sid = await _create_session(mac, project)
        app.state.work.record_of(sid).simulator_udid = SIM_UDID_1
        look_phone = await _pair(mac, port, "look")
        try:
            ws = await look_phone.websocket(f"/ws/sessions/{sid}/preview/stream")
            kind, frame = await ws.next()
            assert (kind, frame) == (b"F", JPEG_BYTES)
            deleted = await mac.delete(f"/api/sessions/{sid}")
            assert deleted.status_code == 200
            with pytest.raises(Left, match="4404"):
                for _ in range(5):
                    await asyncio.wait_for(ws.next(), timeout=2.0)
            calls_after_close = sims.screenshot_calls
            await asyncio.sleep(0.4)
            assert sims.screenshot_calls == calls_after_close
        finally:
            await look_phone.leave()


async def test_preview_prefers_running_project_action(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = (tmp_path / "web").resolve()
    project.mkdir()
    async with _helper(tmp_path, monkeypatch) as (app, mac, _, _token):
        sid = await _create_session(mac, project)
        program = _program(str(project), 5173, sid)
        program.ports = [3000, 5173]
        app.state.work.projects = FakeProjects([program])
        endpoint = f"/api/sessions/{sid}/preview"

        async def launch(url: str, *, auto: bool = True, owner: str = sid) -> dict:
            script = {"name": "Web", "command": "vite", "previewUrl": url, "autoOpenPreview": auto}
            (project / "t3.json").write_text(json.dumps({"scripts": [script]}))
            await app.state.db.save_running_action(
                id="running", project=str(project), session_id=owner, folder=str(project),
                action_id="web", name="Web", command="vite", preview_url=url,
                pid=program.pid, started_at=program.started_at,
            )
            response = await mac.get(endpoint)
            assert response.status_code == 200
            return response.json()

        url = "http://localhost:5173/dashboard"
        preview = await launch(url)
        assert preview["url"] == url
        assert preview["port"] == 5173
        assert preview["project_ports"] == [3000, 5173]
        fallback = "http://127.0.0.1:3000"
        assert (await launch(url, auto=False))["url"] == fallback
        assert (await launch(url, owner="another"))["url"] == fallback
        assert (await launch("http://localhost:9187/other"))["url"] == fallback
        assert (await launch("https://example.org:5173/"))["url"] == fallback
        await launch(url)
        program.started_at = "2026-12-26T00:03:00Z"
        assert (await mac.get(endpoint)).json()["url"] == fallback


async def test_agent_preview_requires_verified_mac_and_taints_loopback(tmp_path, monkeypatch):
    from hypergravity_server.agents.bridge import PermissionBridge
    from hypergravity_server.agents.turn import AgentTurn

    async with _upstream_app() as port, _helper(tmp_path, monkeypatch) as (app, mac, _, _token):
        project = (tmp_path / "site").resolve()
        sid = await _create_session(mac, project)
        agent = app.state.agent
        session = await agent.db.get_session(sid)
        turn = AgentTurn(agent, session, "run")
        bridge = PermissionBridge(proxy_tool=turn.call_proxy_tool, computer=turn)
        origin = f"http://127.0.0.1:{port}"
        app.state.work.projects = FakeProjects([_program(str(project), port, sid)])

        def advertised():
            return "browser_look" in [t["function"]["name"] for t in agent._definitions(session, False)]

        assert not advertised()
        assert not any(t["name"] == "browser_look" for t in bridge._tools())
        assert await turn.call_proxy_tool("browser_look", {}) == (words.OPEN_MAC_VIEW, True)

        class Driver:
            scope = {}
            simulator = False
            async def send_json(self, event):
                payload = {"mode": "app", "origin": origin}
                if self.simulator:
                    payload = {"mode": "simulator", "udid": SIM_UDID_1}
                    if event["tool"] == "simulator_look":
                        assert event["args"]["udid"] == SIM_UDID_1
                        payload = {"text": "Welcome"}
                elif event["tool"] != "preview_context":
                    assert event["origin"] == origin
                    async with httpx.AsyncClient(trust_env=False) as client:
                        payload = (await client.get(origin + "/hello")).json()
                res = await mac.post(f"/api/sessions/{sid}/browser/result", headers={MAC_APP_HEADER: MAC_SECRET},
                                     json={"request_id": event["request_id"], "ok": True, "payload": payload})
                assert res.status_code == 200

        driver = Driver()
        driver.app = app
        hub = app.state.work.browser_commands
        hub.attach(sid, driver)
        assert not advertised()
        await hub.verify(sid, driver)
        assert advertised()
        assert any(t["name"] == "browser_look" for t in bridge._tools())
        assert not hub.driver("other")
        output, failed = await turn.call_proxy_tool("browser_look", {})
        assert not failed and "GET" in output
        assert agent.tainted_by(sid)
        from hypergravity_server.models import ChatMessage, ToolCallItem
        from hypergravity_server.db import utc_now

        tc = ToolCallItem(id="local", name="browser_look", arguments_json="{}")
        msg = ChatMessage(id="local-msg", role="assistant", session_id=sid, tool_calls=[tc], created_at=utc_now())
        await agent.db.add_message(msg)
        await agent._execute_single_tool_call(session_id=sid, run_id="run", assistant_msg=msg, tc=tc)
        assert tc.status == "completed" and "GET" in tc.output
        assert (await turn.call_proxy_tool("browser_look", {"url": "http://localhost:1"}))[1]
        task = asyncio.create_task(turn.call_proxy_tool("browser_click", {"target": "e1"}))
        async with asyncio.timeout(5):
            while not (pending := await agent.db.list_pending_approvals(sid)):
                if task.done():
                    pytest.fail(str(task.result()))
                await asyncio.sleep(0.02)
        assert (await agent.resolve_approval(pending[0].id, "reject", expected_session_id=sid)).ok
        assert (await task)[1]
        driver.simulator = True
        service = app.state.simulators = FakeSimulatorService()
        service.claim(SIM_UDID_1, "other")
        assert (await turn.call_proxy_tool("simulator_look", {}))[1]
        service.release_session("other")
        output, failed = await turn.call_proxy_tool("simulator_look", {})
        assert not failed and "Welcome" in output
        assert (await turn.call_proxy_tool("browser_look", {}))[1]
        hub.detach(sid, driver)
        assert not advertised()
