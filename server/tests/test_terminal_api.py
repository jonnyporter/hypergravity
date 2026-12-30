"""Tests for terminal HTTP/WebSocket routes, phone access gate, revocation, and lifecycle hooks."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from starlette.types import Message

from hypergravity_server import devices as devices_module
from hypergravity_server import terminal_api as terminal_api_module
from hypergravity_server import platform, words
from hypergravity_server.config import load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.files.hiding import without_secrets
from hypergravity_server.main import _purge_session, create_app
from hypergravity_server.files.net import set_global_values
from hypergravity_server.rights import route_scopes, verify_route_scopes
from hypergravity_server.terminal import MAX_EXCERPT_CHARS, MAX_TERMINALS_PER_SESSION
from hypergravity_server.terminal_api import (
    TerminalSocketHub,
    _TerminalSocket,
    _send_frame,
    register_terminal_routes,
)
from tests.phone import DoorPhone, Keys, Left
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient

SECRET = "sk_live_terminal_api_9876543210"
PLAIN_SECRET = "my_plain_secret_word"
FRESH_SECRET = "fresh_live_excerpt_112233445566"


class _LoopbackWS:
    """In-process ASGI WebSocket running on the caller's event loop."""

    def __init__(self, app: FastAPI, path: str, token: str) -> None:
        self._app = app
        self._path = path
        self._token = token
        self._in_queue: asyncio.Queue[Message] = asyncio.Queue()
        self._out_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._ready = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.accepted = False
        self.closed = False
        self.close_code: int | None = None
        self.close_reason: str = ""

    async def __aenter__(self) -> _LoopbackWS:
        self._in_queue.put_nowait({"type": "websocket.connect"})
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": self._path,
            "raw_path": self._path.encode("ascii"),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"authorization", f"Bearer {self._token}".encode("latin-1"))],
            "client": ("127.0.0.1", 50000),
            "server": ("mac", 8765),
            "subprotocols": [],
        }

        async def receive() -> Message:
            return await self._in_queue.get()

        async def send(message: Message) -> None:
            kind = message["type"]
            if kind == "websocket.accept":
                self.accepted = True
                self._ready.set()
            elif kind == "websocket.send":
                self._out_queue.put_nowait({"type": "send", "text": message.get("text"), "bytes": message.get("bytes")})
            elif kind == "websocket.close":
                self.closed = True
                self.close_code = int(message.get("code", 1000))
                self.close_reason = str(message.get("reason") or "")
                self._out_queue.put_nowait({"type": "close", "code": self.close_code, "reason": self.close_reason})
                self._ready.set()

        self._task = asyncio.create_task(self._app(scope, receive, send))
        await asyncio.wait_for(self._ready.wait(), timeout=5.0)
        return self

    async def __aexit__(self, *_exc: object) -> None:
        if not self.closed:
            self._in_queue.put_nowait({"type": "websocket.disconnect", "code": 1000})
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except TimeoutError:
                self._task.cancel()
                with suppress(asyncio.CancelledError):
                    await self._task

    async def send_json(self, payload: dict[str, Any]) -> None:
        self._in_queue.put_nowait({"type": "websocket.receive", "text": json.dumps(payload)})

    async def send_text(self, text: str) -> None:
        self._in_queue.put_nowait({"type": "websocket.receive", "text": text})

    async def send_bytes(self, data: bytes) -> None:
        self._in_queue.put_nowait({"type": "websocket.receive", "bytes": data})

    async def receive_json(self) -> dict[str, Any]:
        item = await self._out_queue.get()
        if item["type"] == "close":
            raise AssertionError(f"Socket closed early: {item['code']} {item['reason']!r}")
        assert isinstance(item["text"], str)
        return json.loads(item["text"])

    async def wait_close(self, timeout: float = 5.0) -> tuple[int, str]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            item = await asyncio.wait_for(self._out_queue.get(), max(0.01, deadline - time.monotonic()))
            if item["type"] == "close":
                return int(item["code"]), str(item["reason"])
        raise AssertionError("Timed out waiting for socket close")


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _decode_b64(data: str) -> str:
    return base64.b64decode(data).decode("utf-8", errors="replace")


async def _collect_output(
    receive_json: Any, predicate: Any, *, timeout: float = 5.0
) -> tuple[str, list[dict[str, Any]]]:
    chunks: list[str] = []
    frames: list[dict[str, Any]] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        left = max(0.01, deadline - time.monotonic())
        frame = await asyncio.wait_for(receive_json(), left)
        frames.append(frame)
        if frame["type"] == "output":
            chunks.append(_decode_b64(str(frame["data"])))
        text = "".join(chunks)
        if predicate(text, frames):
            return text, frames
    raise AssertionError(f"Timed out waiting for terminal output. Got: {''.join(chunks)!r}, frames={frames!r}")


async def _wait_frame(receive_json: Any, kind: str, *, timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        frame = await asyncio.wait_for(receive_json(), max(0.01, deadline - time.monotonic()))
        if frame["type"] == kind:
            return frame
    raise AssertionError(f"Timed out waiting for frame type {kind!r}")


async def _wait_left(stream: Any, *, timeout: float = 2.0) -> Left:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            await asyncio.wait_for(stream.receive_json(), max(0.01, deadline - time.monotonic()))
        except Left as exc:
            return exc
    raise AssertionError("Timed out waiting for phone stream to close")


@pytest.fixture
def env_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    db_path = tmp_path / "state" / "hypergravity.db"
    cfg_path = tmp_path / "state" / "config.json"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SHELL", r"C:\Program Files\Git\bin\bash.exe" if sys.platform == "win32" else "/bin/sh")
    monkeypatch.setenv("PS1", "> ")
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_path))
    set_global_values(None)
    return project, db_path, cfg_path


@pytest.fixture(autouse=True)
def _reset_global_values() -> object:
    yield
    set_global_values(None)


@asynccontextmanager
async def _running_helper(
    project: Path, db_path: Path, cfg_path: Path
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, int, str]]:
    config = load_or_create_config(cfg_path)
    config.default_workspace = str(project)
    listener = free_socket()
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config,
        db=Database(db_path),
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
            yield app, mac, listener.getsockname()[1], config.token


async def _pair(mac: httpx.AsyncClient, port: int, *, rights: str) -> tuple[Keys, DoorPhone]:
    res = await mac.post("/api/pairing", json={"kind": "phone", "rights": rights})
    assert res.status_code == 200, res.text
    keys = Keys.from_code(res.json()["pairing_uri"])
    phone = await DoorPhone.connect(keys, port, name=f"Phone-{rights}")
    # Wait until the server processes the introduction frame before callers patch the device.
    assert (await phone.get("/api/devices/me")).status == 200
    return keys, phone


def test_terminal_routes_declare_all_scope(env_setup: tuple[Path, Path, Path]) -> None:
    project, db_path, cfg_path = env_setup
    isolated = FastAPI(openapi_url=None)

    async def _noop_auth() -> None:
        return None

    register_terminal_routes(isolated, _noop_auth)
    verify_route_scopes(isolated)

    config = load_or_create_config(cfg_path)
    config.default_workspace = str(project)
    app = create_app(config=config, db=Database(db_path), enable_mdns=False, enable_wormhole=False)
    expected = {
        "GET /api/terminals",
        "POST /api/terminals",
        "GET /api/terminals/{terminal_id}/log",
        "POST /api/terminals/{terminal_id}/excerpt",
        "DELETE /api/terminals/{terminal_id}",
        "WS /ws/terminal/{terminal_id}",
    }
    found: dict[str, list[str]] = {}
    for route in app.routes:
        for method in getattr(route, "methods", ["WS"]):
            key = f"{method} {route.path}"
            if key in expected:
                found[key] = route_scopes(route)
    assert found == {key: ["all"] for key in expected}


async def test_terminal_crud_ws_io_resize_scrub_and_restart_history(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup
    assert without_secrets(PLAIN_SECRET) == PLAIN_SECRET
    (project / ".env").write_text(
        f"API_KEY={SECRET}\nPLAIN_KEY={PLAIN_SECRET}\n",
        encoding="utf-8",
    )

    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        assert (await mac.get(f"/api/terminals?session={sid}")).json() == {"terminals": []}
        assert (await mac.get("/api/terminals?session=")).json() == {"terminals": []}

        created = await mac.post(
            "/api/terminals",
            json={"session_id": sid, "title": f"Shell {PLAIN_SECRET}", "cols": 90, "rows": 25},
        )
        assert created.status_code == 200, created.text
        term = created.json()
        tid = term["id"]
        assert term["title"] == "Shell (hidden: PLAIN_KEY)"
        assert PLAIN_SECRET not in term["title"]
        assert term["session_id"] == sid
        assert term["cwd"] == str(project.resolve())
        assert (term["cols"], term["rows"]) == (90, 25)
        assert term["status"] == "running"
        assert term["exit_code"] is None
        assert term["is_history"] is False
        assert term["port"] is None
        assert created.headers.get("cache-control") == "no-store"

        listed = (await mac.get(f"/api/terminals?session={sid}")).json()["terminals"]
        assert [item["id"] for item in listed] == [tid]
        assert listed[0]["title"] == "Shell (hidden: PLAIN_KEY)"

        async with _LoopbackWS(app, f"/ws/terminal/{tid}", token) as ws:
            ready = await ws.receive_json()
            assert ready == {"type": "ready", "is_history": False}

            await ws.send_json({"type": "resize", "cols": 112, "rows": 34})
            await ws.send_json({"type": "input", "data": _b64("stty -echo\nprintf 'RDY_%s\\n' 1\n")})
            await _collect_output(ws.receive_json, lambda text, _f: "RDY_1" in text)
            await ws.send_json(
                {
                    "type": "input",
                    "data": _b64("stty size\ncat .env\nprintf 'DONE_%s\\n' MARK\n"),
                }
            )
            out, _ = await _collect_output(ws.receive_json, lambda text, _f: "DONE_MARK" in text)
            assert "34 112" in out
            assert "(hidden: API_KEY)" in out
            assert SECRET not in out

            # Malformed frames return error frames without breaking the live PTY.
            await ws.send_bytes(b"binary")
            assert (await _wait_frame(ws.receive_json, "error"))["type"] == "error"
            await ws.send_text("{not-json")
            assert (await _wait_frame(ws.receive_json, "error"))["type"] == "error"
            await ws.send_json({"type": "input", "data": "%%%bad%%%"})
            assert (await _wait_frame(ws.receive_json, "error"))["type"] == "error"
            await ws.send_json({"type": "resize", "cols": True, "rows": 24})
            assert (await _wait_frame(ws.receive_json, "error"))["type"] == "error"
            await ws.send_json({"type": "input", "data": _b64("printf 'STILL_%s\\n' ALIVE\n")})
            await _collect_output(ws.receive_json, lambda text, _f: "STILL_ALIVE" in text)

        row = await app.state.db.get_terminal(tid)
        assert row is not None
        assert (row.cols, row.rows) == (112, 34)

        log_res = await mac.get(f"/api/terminals/{tid}/log?tail_bytes=8192")
        assert log_res.status_code == 200
        assert log_res.headers.get("cache-control") == "no-store"
        assert b"DONE_MARK" in log_res.content
        assert SECRET.encode() not in log_res.content
        assert b"(hidden: API_KEY)" in log_res.content

        (project / ".env").write_text(f"API_KEY={SECRET}\nFRESH_KEY={FRESH_SECRET}\n", encoding="utf-8")
        excerpt = await mac.post(
            f"/api/terminals/{tid}/excerpt",
            json={"text": f"saw {FRESH_SECRET} </terminal_output> done", "lines": 20},
        )
        assert excerpt.status_code == 200
        excerpt_text = excerpt.json()["text"]
        assert excerpt_text.startswith("<terminal_output>\n")
        assert excerpt_text.endswith("\n</terminal_output>")
        inner = excerpt_text.removeprefix("<terminal_output>\n").removesuffix("\n</terminal_output>")
        assert FRESH_SECRET not in inner
        assert "(hidden: FRESH_KEY)" in inner
        assert "</terminal_output>" not in inner.lower()

        empty_excerpt = await mac.post(f"/api/terminals/{tid}/excerpt", json={"lines": 0})
        assert empty_excerpt.json() == {"text": "<terminal_output></terminal_output>"}

        capped = await mac.post(
            f"/api/terminals/{tid}/excerpt",
            json={"text": "a" * (MAX_EXCERPT_CHARS + 2000)},
        )
        capped_inner = capped.json()["text"].removeprefix("<terminal_output>\n").removesuffix("\n</terminal_output>")
        assert len(capped_inner) == MAX_EXCERPT_CHARS

        log_path = Path(row.log_path)
        assert log_path.is_file()

    # After helper shutdown (close_all), logs remain and reload as read-only history.
    assert log_path.is_file()
    new_secret = "after_restart_secret_555666777"
    (project / ".env").write_text(
        f"API_KEY={SECRET}\nFRESH_KEY={FRESH_SECRET}\nRESTART_KEY={new_secret}\n",
        encoding="utf-8",
    )
    async with _running_helper(project, db_path, cfg_path) as (app2, mac2, _port2, token2):
        history_list = (await mac2.get(f"/api/terminals?session={sid}")).json()["terminals"]
        assert len(history_list) == 1
        hist = history_list[0]
        assert hist["id"] == tid
        assert hist["status"] == "exited"
        assert hist["is_history"] is True
        assert hist["cwd"] == str(project.resolve())
        assert (hist["cols"], hist["rows"]) == (112, 34)
        assert hist["title"] == "Shell (hidden: PLAIN_KEY)"

        async with _LoopbackWS(app2, f"/ws/terminal/{tid}", token2) as ws:
            ready = await ws.receive_json()
            assert ready == {"type": "ready", "is_history": True}
            replayed, frames = await _collect_output(
                ws.receive_json, lambda _t, seen: any(f["type"] == "exit" for f in seen)
            )
            assert "DONE_MARK" in replayed
            assert SECRET not in replayed
            assert frames[-1]["type"] == "exit"
            await ws.send_json({"type": "input", "data": _b64("ignored\n")})
            await ws.send_text("{not-json")
            assert await asyncio.wait_for(ws.receive_json(), timeout=5.0) == {
                "type": "error",
                "message": "Invalid JSON frame.",
            }
            assert ws.closed is False

        after_excerpt = await mac2.post(
            f"/api/terminals/{tid}/excerpt",
            json={"text": f"reloaded {new_secret}"},
        )
        assert after_excerpt.status_code == 200
        assert new_secret not in after_excerpt.json()["text"]
        assert "(hidden: RESTART_KEY)" in after_excerpt.json()["text"]


async def test_phone_terminal_gate_and_revocation_closes_active_sockets(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, port, _token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        mac_term = (await mac.post("/api/terminals", json={"session_id": sid})).json()["id"]

        _, look_phone = await _pair(mac, port, rights="look")
        _, answer_phone = await _pair(mac, port, rights="answer")
        full_keys, full_phone = await _pair(mac, port, rights="all")
        try:
            for denied in (look_phone, answer_phone):
                assert (await denied.get("/api/terminals")).status == 403
                assert (await denied.request("POST", "/api/terminals", json={"session_id": sid})).status == 403
                assert (await denied.get(f"/api/terminals/{mac_term}/log")).status == 403
                assert (await denied.request("POST", f"/api/terminals/{mac_term}/excerpt", json={})).status == 403
                assert (await denied.request("DELETE", f"/api/terminals/{mac_term}")).status == 403
                with pytest.raises(Left, match="4403"):
                    await denied.websocket(f"/ws/terminal/{mac_term}")

            # Full rights without allow_terminal still denies all terminal routes and sockets.
            for method, path, body in (
                ("GET", f"/api/terminals?session={sid}", None),
                ("POST", "/api/terminals", {"session_id": sid}),
                ("GET", f"/api/terminals/{mac_term}/log", None),
                ("POST", f"/api/terminals/{mac_term}/excerpt", {}),
                ("DELETE", f"/api/terminals/{mac_term}", None),
            ):
                res = await full_phone.request(method, path, json=body)
                assert res.status == 403, f"{method} {path}"
                assert res.json() == {"detail": words.TERMINAL_NOT_ALLOWED}
            with pytest.raises(Left, match="4403"):
                await full_phone.websocket(f"/ws/terminal/{mac_term}")
            assert (await full_phone.request("PATCH", f"/api/devices/{full_keys.id}", json={"allow_terminal": True})).status == 403

            # Mac-only PATCH /api/devices/{id} validation.
            assert (await mac.patch(f"/api/devices/{full_keys.id}", json={})).status_code == 422
            assert (await mac.patch(f"/api/devices/{full_keys.id}", json={"allow_terminal": "true"})).status_code == 422
            assert (await mac.patch(f"/api/devices/{full_keys.id}", json={"rights": "answer", "allow_terminal": True})).status_code == 422
            assert app.state.devices.rights_of(full_keys.id) == "all"
            assert (await mac.patch("/api/devices/missing", json={"allow_terminal": True})).status_code == 404

            look_row = [r for r in (await mac.get("/api/devices")).json()["devices"] if r["rights"] == "look"][0]
            assert (await mac.patch(f"/api/devices/{look_row['id']}", json={"allow_terminal": True})).status_code == 422

            # Grant terminal access without specifying rights.
            granted = await mac.patch(f"/api/devices/{full_keys.id}", json={"allow_terminal": True})
            assert granted.status_code == 200
            assert granted.json()["allow_terminal"] is True

            phone_term = (await full_phone.request("POST", "/api/terminals", json={"session_id": sid})).json()["id"]
            events_ws = await full_phone.websocket("/ws/events")
            term_ws = await full_phone.websocket(f"/ws/terminal/{phone_term}")
            assert await term_ws.receive_json() == {"type": "ready", "is_history": False}
            await term_ws.send_json({"type": "input", "data": _b64("stty -echo\nprintf 'PHONE_%s\\n' OK\n")})
            text, _ = await _collect_output(term_ws.receive_json, lambda out, _f: "PHONE_OK" in out)
            assert "PHONE_OK" in text

            # Revoking allow_terminal closes terminal socket with 4403 while keeping other sockets open.
            downgraded_calls: list[str] = []
            real_on_downgraded = app.state.devices.on_rights_downgraded

            def _track_downgraded(device_id: str) -> None:
                downgraded_calls.append(device_id)
                real_on_downgraded(device_id)

            app.state.devices.on_rights_downgraded = _track_downgraded
            revoked = await mac.patch(f"/api/devices/{full_keys.id}", json={"allow_terminal": False})
            assert revoked.status_code == 200
            assert revoked.json()["allow_terminal"] is False
            closed = await _wait_left(term_ws)
            assert closed.args == (4403,)
            assert downgraded_calls == []

            await events_ws.send_json({"type": "ping"})
            assert await events_ws.receive_json() == {"type": "pong"}
            events_ws.close()
            assert (await full_phone.get("/api/terminals")).status == 403

            # Re-enable, then downgrade rights: fires on_rights_downgraded and aborts channel (1006).
            assert (await mac.patch(f"/api/devices/{full_keys.id}", json={"allow_terminal": True})).status_code == 200
            term_ws2 = await full_phone.websocket(f"/ws/terminal/{phone_term}")
            assert await term_ws2.receive_json() == {"type": "ready", "is_history": False}
            downgraded = await mac.patch(f"/api/devices/{full_keys.id}", json={"rights": "look"})
            assert downgraded.status_code == 200
            assert downgraded.json()["rights"] == "look"
            assert downgraded.json()["allow_terminal"] is False
            assert downgraded_calls == [full_keys.id]
            assert (await _wait_left(term_ws2)).args == (1006,)
            # Setting rights to "look" again does not fire on_rights_downgraded a second time.
            assert (await mac.patch(f"/api/devices/{full_keys.id}", json={"rights": "look"})).status_code == 200
            assert downgraded_calls == [full_keys.id]

            # Re-upgrade rights and enable terminal access in one PATCH, then remove device.
            reconnected = await DoorPhone.connect(full_keys, port, name="Phone-all")
            try:
                both = await mac.patch(
                    f"/api/devices/{full_keys.id}", json={"rights": "all", "allow_terminal": True}
                )
                assert both.status_code == 200
                assert both.json()["rights"] == "all"
                assert both.json()["allow_terminal"] is True
                term_ws3 = await reconnected.websocket(f"/ws/terminal/{phone_term}")
                assert await term_ws3.receive_json() == {"type": "ready", "is_history": False}
                assert (await mac.delete(f"/api/devices/{full_keys.id}")).status_code == 200
                assert (await _wait_left(term_ws3)).args == (1006,)
            finally:
                await reconnected.leave()
        finally:
            await look_phone.leave()
            await answer_phone.leave()
            await full_phone.leave()


async def test_kept_terminal_returns_as_history_without_the_live_shell(
    env_setup: tuple[Path, Path, Path],
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        body = {"session_id": sid, "title": "Build"}
        tid = (await mac.post("/api/terminals", json=body)).json()["id"]
        async with _LoopbackWS(app, f"/ws/terminal/{tid}", token) as ws:
            assert await ws.receive_json() == {"type": "ready", "is_history": False}
            await ws.send_json({"type": "input", "data": _b64("printf 'BUILD_%s\\n' OK\n")})
            await _collect_output(ws.receive_json, lambda out, _: "BUILD_OK" in out)
        assert (await mac.delete(f"/api/terminals/{tid}?keep_log=true")).is_success
        assert app.state.terminals.get_session(tid) is None
        (row,) = (await mac.get(f"/api/terminals?session={sid}")).json()["terminals"]
        assert row["title"] == "Build" and row["is_history"]
        async with _LoopbackWS(app, f"/ws/terminal/{tid}", token) as ws:
            assert await ws.receive_json() == {"type": "ready", "is_history": True}
            await _collect_output(ws.receive_json, lambda out, _: "BUILD_OK" in out)


async def test_cap_delete_keep_log_and_session_delete_cleanup(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        ids = []
        for _ in range(MAX_TERMINALS_PER_SESSION):
            res = await mac.post("/api/terminals", json={"session_id": sid})
            assert res.status_code == 200, res.text
            ids.append(res.json()["id"])

        extra = await mac.post("/api/terminals", json={"session_id": sid})
        assert extra.status_code == 409
        assert extra.json() == {"detail": words.TOO_MANY_TERMINALS}

        # keep_log=true stops the PTY, keeps output, and frees a slot.
        keep = await mac.delete(f"/api/terminals/{ids[0]}?keep_log=true")
        assert keep.status_code == 200
        assert keep.json() == {"deleted": True, "id": ids[0], "keep_log": True}
        assert (await mac.get(f"/api/terminals/{ids[0]}/log")).status_code == 200
        kept_item = [item for item in (await mac.get(f"/api/terminals?session={sid}")).json()["terminals"] if item["id"] == ids[0]][0]
        assert kept_item["status"] == "exited"
        assert kept_item["is_history"] is True

        replacement = await mac.post("/api/terminals", json={"session_id": sid})
        assert replacement.status_code == 200
        new_id = replacement.json()["id"]

        # keep_log=false closes open WS, removes log, and removes DB row.
        async with _LoopbackWS(app, f"/ws/terminal/{new_id}", token) as ws:
            assert await ws.receive_json() == {"type": "ready", "is_history": False}
            deleted = await mac.delete(f"/api/terminals/{new_id}?keep_log=false")
            assert deleted.status_code == 200
            code, _ = await ws.wait_close()
            assert code == 1000
        assert (await mac.get(f"/api/terminals/{new_id}/log")).status_code == 404
        assert await app.state.db.get_terminal(new_id) is None

        # Deleting a session kills PTY process groups, closes sockets, and removes logs/rows.
        pid_file = project / "bg.pid"
        number = "cat /proc/$!/winpid" if sys.platform == "win32" else "echo $!"
        async with _LoopbackWS(app, f"/ws/terminal/{ids[1]}", token) as ws:
            assert await ws.receive_json() == {"type": "ready", "is_history": False}
            await ws.send_json(
                {
                    "type": "input",
                    "data": _b64(f"stty -echo\nsleep 60 & {number} > bg.pid; printf 'BG_%s\\n' UP\n"),
                }
            )
            await _collect_output(ws.receive_json, lambda out, _f: "BG_UP" in out)
            bg_pid = int(pid_file.read_text().strip())

            del_session = await mac.delete(f"/api/sessions/{sid}")
            assert del_session.status_code == 200
            code, _ = await ws.wait_close()
            assert code == 1000

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if not platform.is_process_alive(bg_pid):
                break
            await asyncio.sleep(0.02)
        else:
            pytest.fail(f"Child process {bg_pid} survived delete_session")

        assert not (db_path.parent / "terminals" / sid).exists()
        assert await app.state.db.list_terminals(sid) == []


async def test_undo_delete_preserves_terminal_until_purge(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        tid = (await mac.post("/api/terminals", json={"session_id": sid})).json()["id"]

        soft = await mac.delete(f"/api/sessions/{sid}?undo=true")
        assert soft.status_code == 200
        assert (db_path.parent / "terminals" / sid).is_dir()
        restored = await mac.post(f"/api/sessions/{sid}/undo-delete")
        assert restored.status_code == 200
        assert [t["id"] for t in (await mac.get(f"/api/terminals?session={sid}")).json()["terminals"]] == [tid]

        soft2 = await mac.delete(f"/api/sessions/{sid}?undo=true")
        assert soft2.status_code == 200
        task = app.state.pending_purges.pop(sid)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

        async with _LoopbackWS(app, f"/ws/terminal/{tid}", token) as ws:
            assert await ws.receive_json() == {"type": "ready", "is_history": False}
            await _purge_session(app, sid, broadcast=False)
            code, _ = await ws.wait_close()
            assert code == 1000

        assert not (db_path.parent / "terminals" / sid).exists()
        assert await app.state.db.list_terminals(sid) == []


async def test_terminal_validation_errors(env_setup: tuple[Path, Path, Path]) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        assert (await mac.get("/api/terminals?session=..")).status_code == 400
        assert (await mac.post("/api/terminals", json={"session_id": "missing"})).status_code == 404
        assert (await mac.post("/api/terminals", json={"session_id": "s1", "cols": True})).status_code == 422
        assert (await mac.post("/api/terminals", json={"session_id": "s1", "rows": False})).status_code == 422
        assert (await mac.get("/api/terminals/missing/log")).status_code == 404
        assert (await mac.post("/api/terminals/missing/excerpt", json={})).status_code == 404
        assert (await mac.delete("/api/terminals/missing")).status_code == 404
        assert (await mac.delete("/api/terminals/missing?keep_log=true")).status_code == 404

        async with _LoopbackWS(app, "/ws/terminal/missing", token) as ws:
            assert ws.accepted is False
            assert ws.close_code == 4404

        async with _LoopbackWS(app, "/ws/terminal/bad!id", token) as ws:
            assert ws.accepted is False
            assert ws.close_code == 4400


async def test_live_ws_replay_and_subscribe_never_drops_output(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        tid = (await mac.post("/api/terminals", json={"session_id": sid})).json()["id"]
        live = app.state.terminals.get_session(tid)
        assert live is not None
        live._emit_output("before\n")

        real_refresh = live.refresh_secrets
        real_subscribe = live.subscribe

        async def _refresh_then_emit(*, force: bool = False) -> None:
            await real_refresh(force=force)
            live._emit_output("during\n")

        def _subscribe_then_emit() -> asyncio.Queue[dict[str, Any]]:
            q = real_subscribe()
            live._emit_output("after\n")
            return q

        live.refresh_secrets = _refresh_then_emit  # type: ignore[method-assign]
        live.subscribe = _subscribe_then_emit  # type: ignore[method-assign]

        async with _LoopbackWS(app, f"/ws/terminal/{tid}", token) as ws:
            assert await ws.receive_json() == {"type": "ready", "is_history": False}
            out, _ = await _collect_output(
                ws.receive_json,
                lambda text, _f: "before\n" in text and "during\n" in text and "after\n" in text,
            )
            assert out.count("before\n") == 1
            assert out.count("during\n") == 1
            assert out.count("after\n") == 1


async def test_create_terminal_aborts_on_concurrent_session_delete(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup
    for undo in (False, True):
        async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, _token):
            sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
            real_create = app.state.terminals.create
            spawned: list[Any] = []

            async def _create_then_delete(*args: Any, **kwargs: Any) -> Any:
                term = await real_create(*args, **kwargs)
                spawned.append(term)
                suffix = "?undo=true" if undo else ""
                deleted = await mac.delete(f"/api/sessions/{sid}{suffix}")
                assert deleted.status_code == 200
                return term

            app.state.terminals.create = _create_then_delete
            res = await mac.post("/api/terminals", json={"session_id": sid})
            assert res.status_code == 404
            assert spawned
            assert await app.state.db.list_terminals(sid) == []
            assert app.state.terminals.get(spawned[0].id) is None
            assert not spawned[0].log_path.exists()


async def test_patch_device_rights_and_allow_terminal_is_atomic(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, port, _token):
        keys, phone = await _pair(mac, port, rights="look")
        try:
            changed: list[str] = []
            app.state.devices.on_change = changed.append
            real_update = devices_module.update_saved_config
            writes = 0

            def _fail_write(_changes: dict[str, Any]) -> None:
                raise OSError(28, "No space left on device")

            def _count_write(changes: dict[str, Any]) -> None:
                nonlocal writes
                writes += 1
                real_update(changes)

            monkeypatch.setattr(devices_module, "update_saved_config", _fail_write)
            failed = await mac.patch(
                f"/api/devices/{keys.id}", json={"rights": "all", "allow_terminal": True}
            )
            assert failed.status_code == 507
            assert failed.headers["cache-control"] == "no-store"
            assert app.state.db.disk_warning
            assert app.state.devices.rights_of(keys.id) == "look"
            assert app.state.devices.allows_terminal(keys.id) is False
            assert changed == []

            monkeypatch.setattr(devices_module, "update_saved_config", _count_write)
            ok = await mac.patch(
                f"/api/devices/{keys.id}", json={"rights": "all", "allow_terminal": True}
            )
            assert ok.status_code == 200
            assert ok.json()["rights"] == "all"
            assert ok.json()["allow_terminal"] is True
            assert writes == 1
            assert changed == [keys.id]
        finally:
            await phone.leave()


async def test_terminal_roots_preserve_moved_cwd_and_soft_deleted_copy_of(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project_a, db_path, cfg_path = env_setup
    project_b = project_a.parent / "project_b"
    project_b.mkdir()
    copy_dir = project_a.parent / "copy_dir"
    copy_dir.mkdir()
    secret_a = "plain_secret_from_alpha"
    secret_b = "plain_secret_from_bravo"
    secret_copy_root = "plain_secret_from_orig"
    assert without_secrets(secret_a) == secret_a
    assert without_secrets(secret_b) == secret_b
    assert without_secrets(secret_copy_root) == secret_copy_root
    (project_a / ".env").write_text(f"ALPHA_KEY={secret_a}\n", encoding="utf-8")
    (project_b / ".env").write_text(f"BRAVO_KEY={secret_b}\n", encoding="utf-8")

    async with _running_helper(project_a, db_path, cfg_path) as (app, mac, _port, _token):
        # Case A: session moved from project_a to project_b.
        sid_moved = (await mac.post("/api/sessions", json={"workspace_path": str(project_a)})).json()["id"]
        tid_moved = (await mac.post("/api/terminals", json={"session_id": sid_moved})).json()["id"]
        moved = await mac.patch(f"/api/sessions/{sid_moved}", json={"workspace_path": str(project_b)})
        assert moved.status_code == 200

        # Case B: copy session soft-deleted after terminal creation.
        (project_a / ".env").write_text(
            f"ALPHA_KEY={secret_a}\nORIG_KEY={secret_copy_root}\n", encoding="utf-8"
        )
        sid_copy = "copy-soft-del-1"
        await app.state.db.create_session(
            session_id=sid_copy,
            title="Copy",
            workspace_path=str(copy_dir.resolve()),
            copy_of=str(project_a.resolve()),
            agent_id="local",
            model_id="default",
            reasoning_effort="medium",
            agent_mode="agent",
            sandbox_policy="workspace",
            context_length=32768,
            auto_approve=False,
        )
        tid_copy = (await mac.post("/api/terminals", json={"session_id": sid_copy})).json()["id"]
        soft = await mac.delete(f"/api/sessions/{sid_copy}?undo=true")
        assert soft.status_code == 200
        task = app.state.pending_purges.pop(sid_copy)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

        # Simulate a non-live terminal while the soft-deleted copy still awaits purge.
        await app.state.terminals.close_all()
        app.state.terminals._sessions.pop(tid_copy, None)
        res_copy = await mac.post(
            f"/api/terminals/{tid_copy}/excerpt",
            json={"text": f"{secret_copy_root}"},
        )
        assert res_copy.status_code == 200
        copy_text = res_copy.json()["text"]
        assert secret_copy_root not in copy_text and "(hidden: ORIG_KEY)" in copy_text

    async with _running_helper(project_a, db_path, cfg_path) as (_app2, mac2, _port2, _token2):
        res_moved = await mac2.post(
            f"/api/terminals/{tid_moved}/excerpt",
            json={"text": f"{secret_a} and {secret_b}"},
        )
        assert res_moved.status_code == 200
        moved_text = res_moved.json()["text"]
        assert secret_a not in moved_text and "(hidden: ALPHA_KEY)" in moved_text
        assert secret_b not in moved_text and "(hidden: BRAVO_KEY)" in moved_text


async def test_teardown_and_non_revocation_close_semantics(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup
    hub = TerminalSocketHub()
    await hub.close_all()
    closed_entry = _TerminalSocket(ws=None, device_id=None, session_id="s1", terminal_id="t1")  # type: ignore[arg-type]
    assert hub.add(closed_entry) is False
    assert closed_entry.revoked is True

    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        tid = (await mac.post("/api/terminals", json={"session_id": sid})).json()["id"]

        # Closing a terminal via hub emits 1000 without words.TERMINAL_NOT_ALLOWED
        # and wakes websocket.receive() without waiting for a client disconnect frame.
        live = app.state.terminals.get_session(tid)
        assert live is not None
        async with _LoopbackWS(app, f"/ws/terminal/{tid}", token) as ws:
            assert await ws.receive_json() == {"type": "ready", "is_history": False}
            assert ws._task is not None
            await app.state.terminal_sockets.close_terminal(tid, code=1000, reason="")
            code, reason = await ws.wait_close()
            assert code == 1000
            assert reason == ""
            await asyncio.wait_for(ws._task, timeout=1.5)
            assert not ws._task.cancelled()
            assert not live._subscribers
            assert not app.state.live_sockets

        # Teardown flag refuses new terminals and cleans up if flipped mid-create.
        app.state.terminals_closing = True
        assert (await mac.post("/api/terminals", json={"session_id": sid})).status_code == 503

        app.state.terminals_closing = False
        real_create = app.state.terminals.create
        spawned: list[Any] = []

        async def _create_during_close(*args: Any, **kwargs: Any) -> Any:
            term = await real_create(*args, **kwargs)
            spawned.append(term)
            app.state.terminals_closing = True
            return term

        app.state.terminals.create = _create_during_close
        res = await mac.post("/api/terminals", json={"session_id": sid})
        assert res.status_code == 503
        assert spawned
        assert app.state.terminals.get(spawned[0].id) is None
        assert not spawned[0].log_path.exists()
        app.state.terminals_closing = False


async def test_close_entry_waits_for_inflight_send_and_forward_error_cleans_up(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup

    class _SlowSendWS:
        def __init__(self, *, release_after: float | None = None) -> None:
            self.in_send = asyncio.Event()
            self.send_done = asyncio.Event()
            self.closed_code: int | None = None
            self.overlapped = False
            self._release_after = release_after

        async def send_json(self, _frame: dict[str, Any]) -> None:
            self.in_send.set()
            try:
                if self._release_after is None:
                    await asyncio.Event().wait()
                else:
                    await asyncio.sleep(self._release_after)
            finally:
                self.in_send.clear()
                self.send_done.set()

        async def close(self, code: int = 1000, reason: str = "") -> None:
            del reason
            self.overlapped = self.in_send.is_set()
            self.closed_code = code

    # Case 1: sender_task is cancelled and awaited before ws.close().
    hub = TerminalSocketHub()
    ws_sender = _SlowSendWS()
    entry = _TerminalSocket(ws=ws_sender, device_id=None, session_id="s1", terminal_id="t1")  # type: ignore[arg-type]
    assert hub.add(entry) is True
    entry.sender_task = asyncio.create_task(_send_frame(entry, {"type": "output", "data": ""}))
    await asyncio.wait_for(ws_sender.in_send.wait(), timeout=2.0)
    await hub.close_terminal("t1", code=1000)
    assert ws_sender.send_done.is_set()
    assert ws_sender.overlapped is False
    assert ws_sender.closed_code == 1000

    # Case 2: replay/error _send_frame holding send_lock finishes before ws.close().
    ws_replay = _SlowSendWS(release_after=0.05)
    replay_entry = _TerminalSocket(ws=ws_replay, device_id=None, session_id="s1", terminal_id="t2")  # type: ignore[arg-type]
    assert hub.add(replay_entry) is True
    replay_task = asyncio.create_task(_send_frame(replay_entry, {"type": "output", "data": ""}))
    await asyncio.wait_for(ws_replay.in_send.wait(), timeout=2.0)
    await hub.close_terminal("t2", code=1000)
    await asyncio.wait_for(replay_task, timeout=2.0)
    assert ws_replay.send_done.is_set()
    assert ws_replay.overlapped is False
    assert ws_replay.closed_code == 1000

    # Case 3: send failure inside _forward() closes with 1011, wakes receive(), and cleans up.
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        tid = (await mac.post("/api/terminals", json={"session_id": sid})).json()["id"]
        live = app.state.terminals.get_session(tid)
        assert live is not None
        in_queue: asyncio.Queue[Message] = asyncio.Queue()
        out_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        ready = asyncio.Event()
        in_queue.put_nowait({"type": "websocket.connect"})
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": f"/ws/terminal/{tid}",
            "raw_path": f"/ws/terminal/{tid}".encode("ascii"),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"authorization", f"Bearer {token}".encode("latin-1"))],
            "client": ("127.0.0.1", 50000),
            "server": ("mac", 8765),
            "subprotocols": [],
        }

        async def receive() -> Message:
            return await in_queue.get()

        async def send(message: Message) -> None:
            if message["type"] == "websocket.accept":
                ready.set()
            elif message["type"] == "websocket.send":
                payload = json.loads(str(message["text"]))
                if payload.get("type") == "output" and b"boom" in base64.b64decode(payload["data"]):
                    raise RuntimeError("send failed")
                if payload.get("type") == "ready":
                    out_queue.put_nowait(payload)
            elif message["type"] == "websocket.close":
                out_queue.put_nowait({"type": "close", "code": int(message.get("code", 1000))})

        task = asyncio.create_task(app(scope, receive, send))
        await asyncio.wait_for(ready.wait(), timeout=2.0)
        assert (await asyncio.wait_for(out_queue.get(), timeout=2.0)) == {"type": "ready", "is_history": False}
        live._emit_output("boom\n")
        assert (await asyncio.wait_for(out_queue.get(), timeout=2.0)) == {"type": "close", "code": 1011}
        await asyncio.wait_for(task, timeout=1.5)
        assert not live._subscribers
        assert not app.state.live_sockets


async def test_delete_terminal_closes_sockets_before_pty_teardown(
    env_setup: tuple[Path, Path, Path]
) -> None:
    project, db_path, cfg_path = env_setup
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        tid = (await mac.post("/api/terminals", json={"session_id": sid})).json()["id"]
        real_delete = app.state.terminals.delete
        observed: dict[str, Any] = {}

        async with _LoopbackWS(app, f"/ws/terminal/{tid}", token) as ws:
            assert await ws.receive_json() == {"type": "ready", "is_history": False}

            async def _spy_delete(terminal_id: str, *, keep_log: bool = False) -> bool:
                drained: list[dict[str, Any]] = []
                while not ws._out_queue.empty():
                    drained.append(ws._out_queue.get_nowait())
                observed["closed"] = ws.closed
                observed["close_code"] = ws.close_code
                observed["drained"] = drained
                return await real_delete(terminal_id, keep_log=keep_log)

            app.state.terminals.delete = _spy_delete
            res = await mac.delete(f"/api/terminals/{tid}?keep_log=false")
            assert res.status_code == 200
            assert observed["closed"] is True
            assert observed["close_code"] == 1000
            sent_types = [
                json.loads(item["text"])["type"]
                for item in observed["drained"]
                if item["type"] == "send" and isinstance(item.get("text"), str)
            ]
            assert "exit" not in sent_types
            assert ws._task is not None
            await asyncio.wait_for(ws._task, timeout=1.5)


async def test_terminal_websocket_rechecks_access_before_accept_and_bounds_close(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup

    async def _run_raw_ws(
        app: FastAPI,
        path: str,
        *,
        phone_id: str | None = None,
        token: str | None = None,
        hang_close: bool = False,
        on_after_ready: Any = None,
    ) -> tuple[bool, int | None, str]:
        in_queue: asyncio.Queue[Message] = asyncio.Queue()
        in_queue.put_nowait({"type": "websocket.connect"})
        headers = [(b"authorization", f"Bearer {token}".encode("latin-1"))] if token else []
        scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "root_path": "",
            "headers": headers,
            "client": ("127.0.0.1", 50000),
            "server": ("mac", 8765),
            "subprotocols": [],
        }
        if phone_id is not None:
            scope["phone"] = phone_id
        accepted = False
        close_code: int | None = None
        close_reason = ""

        async def receive() -> Message:
            return await in_queue.get()

        async def send(message: Message) -> None:
            nonlocal accepted, close_code, close_reason
            kind = message["type"]
            if kind == "websocket.accept":
                accepted = True
            elif kind == "websocket.send" and on_after_ready is not None:
                on_after_ready()
            elif kind == "websocket.close":
                close_code = int(message.get("code", 1000))
                close_reason = str(message.get("reason") or "")
                if hang_close:
                    await asyncio.Event().wait()

        await asyncio.wait_for(app(scope, receive, send), timeout=1.5)
        return accepted, close_code, close_reason

    async with _running_helper(project, db_path, cfg_path) as (app, mac, port, token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        tid = (await mac.post("/api/terminals", json={"session_id": sid})).json()["id"]
        full_keys, full_phone = await _pair(mac, port, rights="all")
        try:
            assert (await mac.patch(f"/api/devices/{full_keys.id}", json={"allow_terminal": True})).status_code == 200
            real_roots = terminal_api_module._terminal_roots

            async def _roots_then_revoke(*args: Any, **kwargs: Any) -> tuple[str | None, str | None]:
                result = await real_roots(*args, **kwargs)
                app.state.devices.set_allow_terminal(full_keys.id, False)
                return result

            monkeypatch.setattr(terminal_api_module, "_terminal_roots", _roots_then_revoke)
            accepted, code, reason = await _run_raw_ws(
                app, f"/ws/terminal/{tid}", phone_id=full_keys.id
            )
            assert accepted is False
            assert code == 4403
            assert reason == words.TERMINAL_NOT_ALLOWED

            monkeypatch.setattr(terminal_api_module, "_terminal_roots", real_roots)
            monkeypatch.setattr(terminal_api_module, "_CLOSE_TIMEOUT_SECONDS", 0.05)

            accepted_bad, code_bad, _ = await _run_raw_ws(
                app, "/ws/terminal/bad!id", token=token, hang_close=True
            )
            assert accepted_bad is False and code_bad == 4400

            accepted_miss, code_miss, _ = await _run_raw_ws(
                app, "/ws/terminal/missing", token=token, hang_close=True
            )
            assert accepted_miss is False and code_miss == 4404

            # Hub revocation after ready emits 4403 before ASGI returns, even with a hanging close().
            live = app.state.terminals.get_session(tid)
            assert live is not None
            live._emit_output("replay line\n")
            assert (await mac.patch(f"/api/devices/{full_keys.id}", json={"allow_terminal": True})).status_code == 200
            accepted_rep, code_rep, reason_rep = await _run_raw_ws(
                app,
                f"/ws/terminal/{tid}",
                phone_id=full_keys.id,
                hang_close=True,
                on_after_ready=lambda: app.state.devices.set_allow_terminal(full_keys.id, False),
            )
            assert accepted_rep is True
            assert code_rep == 4403
            assert reason_rep == words.TERMINAL_NOT_ALLOWED

            # Flipping access without hub revocation hits _send_replay's own bounded _safe_close().
            assert (await mac.patch(f"/api/devices/{full_keys.id}", json={"allow_terminal": True})).status_code == 200
            real_has_access = terminal_api_module.has_terminal_access
            replay_revoked = False

            def _toggle_after_ready(conn: Any) -> bool:
                return False if replay_revoked else real_has_access(conn)

            def _flip_revoked() -> None:
                nonlocal replay_revoked
                replay_revoked = True

            monkeypatch.setattr(terminal_api_module, "has_terminal_access", _toggle_after_ready)
            accepted_own, code_own, reason_own = await _run_raw_ws(
                app,
                f"/ws/terminal/{tid}",
                phone_id=full_keys.id,
                hang_close=True,
                on_after_ready=_flip_revoked,
            )
            assert accepted_own is True
            assert code_own == 4403
            assert reason_own == words.TERMINAL_NOT_ALLOWED
        finally:
            await full_phone.leave()


async def test_create_terminal_syncs_exited_or_shutdown_state_mid_save(
    env_setup: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, db_path, cfg_path = env_setup
    real_save = terminal_api_module._save_terminal_if_session_live

    # Case 1: shutdown flips terminals_closing and closes terminals mid-save -> 503 and cleaned up.
    async with _running_helper(project, db_path, cfg_path) as (app, mac, _port, _token):
        sid = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
        saved_ids: list[str] = []

        async def _save_then_shutdown(database: Any, info: Any, *, title: str) -> Any:
            saved = await real_save(database, info, title=title)
            saved_ids.append(info.id)
            app.state.terminals_closing = True
            await app.state.terminals.close_all()
            return saved

        monkeypatch.setattr(terminal_api_module, "_save_terminal_if_session_live", _save_then_shutdown)
        res = await mac.post("/api/terminals", json={"session_id": sid})
        assert res.status_code == 503
        assert saved_ids
        assert await app.state.db.get_terminal(saved_ids[0]) is None
        assert app.state.terminals.get(saved_ids[0]) is None
        app.state.terminals_closing = False

    # Case 2: terminal exits mid-save without terminals_closing -> DB row is updated to exited.
    async with _running_helper(project, db_path, cfg_path) as (app2, mac2, _port2, _token2):
        sid2 = (await mac2.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]

        async def _save_then_close_all(database: Any, info: Any, *, title: str) -> Any:
            saved = await real_save(database, info, title=title)
            await app2.state.terminals.close_all()
            return saved

        monkeypatch.setattr(terminal_api_module, "_save_terminal_if_session_live", _save_then_close_all)
        res2 = await mac2.post("/api/terminals", json={"session_id": sid2})
        assert res2.status_code == 200
        body2 = res2.json()
        assert body2["status"] == "exited"
        row2 = await app2.state.db.get_terminal(body2["id"])
        assert row2 is not None
        assert row2.status == "exited"
        assert row2.exit_code == body2["exit_code"]
