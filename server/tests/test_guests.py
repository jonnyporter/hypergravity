"""Single-session guest links, encrypted PSK storage, relay proof guards, scrubbing, and review."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sqlite3
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from hypergravity_server import guests as guests_module
from hypergravity_server import words
from hypergravity_server.channel import Phone
from hypergravity_server.config import ServerConfig, decode_key, load_or_create_config
from hypergravity_server.db import Database, utc_now
from hypergravity_server.devices import GUEST_PREFIX, MAX_TOTAL_GUEST_CONNECTIONS, Devices
from hypergravity_server.files import net as net_module
from hypergravity_server.guests import MAX_SUGGESTION_CHARS, SUGGESTIONS_PER_MINUTE, GuestError, Guests
from hypergravity_server.main import create_app
from hypergravity_server.models import ChatMessage, PlanStep, ToolCallItem
from hypergravity_server.relay import MAX_PEERS, Relay
from hypergravity_server.rights import route_scopes
from hypergravity_server.work import RepoRecord, WorkRecord
from tests.phone import DoorPhone, Keys, Left, Refused
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient

_EXPECTED_GUEST_SCOPES = {
    "GET /api/guests": "look",
    "POST /api/guests": "all",
    "DELETE /api/guests/{guest_id}": "all",
    "POST /api/sessions/{session_id}/suggestions/{sid}": "answer",
    "GET /api/guests/view": "guest",
    "GET /api/guests/changes": "guest",
    "POST /api/guests/suggest": "guest",
    "WS /ws/guest": "guest",
}


class _MockRelayState:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.post_response: tuple[int, str, str] = (200, "application/json", '{"status":"ok"}')
        self.delete_response: tuple[int, str, str] = (204, "text/plain", "")


@contextmanager
def _mock_relay_http() -> Iterator[tuple[str, _MockRelayState]]:
    state = _MockRelayState()

    class Handler(BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            body = self.rfile.read(length).decode("utf-8") if length else ""
            state.requests.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "host_auth": self.headers.get("X-Wormhole-Host-Auth"),
                    "body": body,
                }
            )
            status, content_type, payload = (
                state.post_response if self.command == "POST" else state.delete_response
            )
            if self.command == "POST" and status in (200, 201, 204):
                now_seconds = int(time.time())
                try:
                    parsed_body = json.loads(body) if body else None
                except ValueError:
                    parsed_body = None
                expires_at = parsed_body.get("expires_at") if isinstance(parsed_body, dict) else None
                if (
                    isinstance(expires_at, bool)
                    or not isinstance(expires_at, int)
                    or expires_at <= now_seconds
                    or expires_at > now_seconds + 30 * 86400
                ):
                    status, content_type, payload = (
                        400,
                        "application/json",
                        '{"status":"invalid_expiry"}',
                    )
            encoded = payload.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Connection", "close")
            self.end_headers()
            if encoded:
                self.wfile.write(encoded)

        def do_GET(self) -> None:
            # Park Relay's background WebSocket loop immediately so tests stay quiet.
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()

        def do_POST(self) -> None:
            self._handle()

        def do_DELETE(self) -> None:
            self._handle()

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


@asynccontextmanager
async def _running_helper(
    tmp_path: Path,
    *,
    relay_url: str | None = None,
    db_path: Path | None = None,
    config: ServerConfig | None = None,
) -> AsyncIterator[tuple[Any, httpx.AsyncClient, int]]:
    cfg = config or load_or_create_config()
    cfg.default_workspace = str(tmp_path)
    if relay_url is not None:
        cfg.wormhole_url = relay_url
    listener = free_socket()
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=cfg,
        db=Database(db_path or tmp_path / "db"),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=relay_url is not None,
        network=listener,
    )
    async with app.router.lifespan_context(app):
        if relay_url is not None:
            app.state.relay.url = relay_url
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://mac",
            headers={"Authorization": f"Bearer {cfg.token}"},
        ) as mac:
            yield app, mac, listener.getsockname()[1]


def _parse_guest_link(link: str) -> dict[str, str]:
    base, fragment = link.split("#", 1)
    room_id, guest_proof, mac_pub, guest_id, noise_psk = fragment.split(".")
    return {
        "base": base,
        "room_id": room_id,
        "guest_proof": guest_proof,
        "mac_pub": mac_pub,
        "guest_id": guest_id,
        "noise_psk": noise_psk,
    }


def _guest_keys(parsed: dict[str, str]) -> Keys:
    return Keys(decode_key(parsed["mac_pub"]), decode_key(parsed["noise_psk"]))


async def _connect_guest(
    parsed: dict[str, str], port: int, *, token: str | None = None, guest_id: str | None = None, name: str = "Sam"
) -> DoorPhone:
    about: dict[str, Any] = {
        "name": name,
        "guest_id": parsed["guest_id"] if guest_id is None else guest_id,
        "token": parsed["guest_proof"] if token is None else token,
    }
    return await DoorPhone.connect(_guest_keys(parsed), port, **about)


async def _pair_with(mac: httpx.AsyncClient, port: int, *, rights: str) -> tuple[Keys, DoorPhone]:
    answer = await mac.post("/api/pairing", json={"kind": "phone", "rights": rights})
    assert answer.status_code == 200
    keys = Keys.from_code(answer.json()["pairing_uri"])
    phone = await DoorPhone.connect(keys, port)
    return keys, phone


def _table_names(db_path: Path) -> set[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        return {str(row[0]) for row in rows}
    finally:
        conn.close()


def _init_git_repo(folder: Path) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "-b", "main"], cwd=folder, env=env, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=folder, env=env, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=folder, env=env, check=True, capture_output=True)


def test_guest_route_scopes(tmp_path: Path) -> None:
    config = ServerConfig(token="t" * 32, default_workspace=str(tmp_path))
    app = create_app(config=config, enable_mdns=False, enable_wormhole=False)
    actual: dict[str, list[str]] = {}
    for route in app.routes:
        for method in getattr(route, "methods", ["WS"]):
            actual[f"{method} {route.path}"] = route_scopes(route)
    for key, expected in _EXPECTED_GUEST_SCOPES.items():
        assert actual.get(key) == [expected], key


async def test_lazy_tables_and_encrypted_storage(tmp_path: Path) -> None:
    db_path = tmp_path / "guests.db"
    with _mock_relay_http() as (relay_url, relay_state):
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path) as (app, mac, _):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path), "title": "Router fix"})).json()["id"]
            assert (await mac.get("/api/guests")).json() == {"links": []}
            detail = (await mac.get(f"/api/sessions/{session}")).json()
            assert detail["suggestions"] == []
            assert not ({"guest_links", "guest_suggestions"} & _table_names(db_path))

            res = await mac.post(
                "/api/guests", json={"session_id": session, "ttl": "week", "label": "  Sam\n\x1b[31m "}
            )
            assert res.status_code == 200
            assert res.headers["cache-control"] == "no-store"
            body = res.json()
            assert body["relay_registered"] is True
            assert body["label"] == "Sam [31m"
            assert body["ttl"] == "week"
            assert body["session_title"] == "Router fix"

            parsed = _parse_guest_link(body["link"])
            assert parsed["base"] == f"{relay_url}/guest"
            assert parsed["room_id"] == app.state.config.wormhole_room_id
            assert parsed["mac_pub"] == app.state.devices.public_key
            assert parsed["guest_id"] == body["id"]

            expected_proof_hash = hashlib.sha256(parsed["guest_proof"].encode("utf-8")).hexdigest()
            assert len(relay_state.requests) == 1
            reg_req = relay_state.requests[0]
            assert reg_req["method"] == "POST"
            assert reg_req["path"] == f"/v1/guests/{app.state.config.wormhole_room_id}"
            assert reg_req["host_auth"] == app.state.relay.host_auth
            assert parsed["guest_proof"] not in reg_req["body"]
            reg_body = json.loads(reg_req["body"])
            assert reg_body["proof_hash"] == expected_proof_hash
            now_seconds = int(time.time())
            assert isinstance(reg_body["expires_at"], int) and not isinstance(reg_body["expires_at"], bool)
            assert now_seconds < reg_body["expires_at"] <= now_seconds + 7 * 86400 + 5

            assert {"guest_links", "guest_suggestions"} <= _table_names(db_path)

            # Force a checkpoint so plaintext checks cover the persisted database bytes.
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute("PRAGMA wal_checkpoint(FULL)")
                row = conn.execute(
                    "SELECT token_hash, proof_hash, psk_enc FROM guest_links WHERE id = ?", (body["id"],)
                ).fetchone()
            finally:
                conn.close()
            assert row is not None
            token_hash, proof_hash, psk_enc = row
            assert token_hash == expected_proof_hash
            assert proof_hash == expected_proof_hash
            assert isinstance(psk_enc, bytes) and len(psk_enc) >= 1 + 12 + 32 + 16
            raw_db = db_path.read_bytes()
            assert parsed["noise_psk"].encode() not in raw_db
            assert decode_key(parsed["noise_psk"]) not in raw_db
            assert parsed["guest_proof"].encode() not in raw_db

            listed = (await mac.get("/api/guests")).json()["links"]
            assert len(listed) == 1
            entry = listed[0]
            for secret_key in ("link", "psk", "psk_enc", "token", "token_hash", "guest_proof", "proof_hash", "secret_id"):
                assert secret_key not in entry
            assert entry["id"] == body["id"]
            assert entry["active"] is True
            assert entry["connected"] is False
            assert entry["pending_suggestions"] == 0


async def test_keychain_and_relay_guards_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "guards.db"
    # Relay off and unknown session fail before touching Keychain.
    async with _running_helper(tmp_path, relay_url=None, db_path=db_path) as (_, mac, _):
        kc_calls: list[bool] = []

        def forbid_keychain(*, create: bool = True) -> bytes | None:
            kc_calls.append(create)
            return None

        with monkeypatch.context() as mp:
            mp.setattr(guests_module, "key_of_this_mac", forbid_keychain)
            missing = await mac.post("/api/guests", json={"session_id": "missing", "ttl": "day"})
            assert missing.status_code == 404
            assert kc_calls == []

            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            res = await mac.post("/api/guests", json={"session_id": session, "ttl": "day"})
            assert res.status_code == 503
            assert res.json()["detail"] == words.GUEST_RELAY_OFF
            assert kc_calls == []
            assert "guest_links" not in _table_names(db_path)

    # Relay lacking p8-2 routes (404/405/501) or failing (500) stores no link and returns none.
    with _mock_relay_http() as (relay_url, relay_state):
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path) as (_, mac, _):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            for response in (
                (404, "text/plain", "Not Found"),
                (405, "text/plain", "Method Not Allowed"),
                (501, "text/plain", "Not Implemented"),
                (500, "application/json", '{"status":"error"}'),
            ):
                relay_state.post_response = response
                res = await mac.post("/api/guests", json={"session_id": session, "ttl": "day"})
                assert res.status_code == 503
                assert res.json()["detail"] == words.GUEST_RELAY_UNAVAILABLE
                assert "link" not in res.json()
                assert (await mac.get("/api/guests")).json() == {"links": []}
                assert "guest_links" not in _table_names(db_path)

            # Missing Keychain key refuses creation before contacting relay.
            relay_state.requests.clear()
            relay_state.post_response = (200, "application/json", '{"status":"ok"}')
            monkeypatch.delenv("HYPERGRAVITY_KEEP_KEY", raising=False)
            res = await mac.post("/api/guests", json={"session_id": session, "ttl": "day"})
            assert res.status_code == 503
            assert res.json()["detail"] == words.GUEST_KEYCHAIN_UNAVAILABLE
            assert relay_state.requests == []
            assert "guest_links" not in _table_names(db_path)


async def test_revoke_handles_missing_and_failing_relay_route(tmp_path: Path) -> None:
    db_path = tmp_path / "revoke.db"
    with _mock_relay_http() as (relay_url, relay_state):
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day"})).json()
            parsed = _parse_guest_link(created["link"])
            proof_hash = hashlib.sha256(parsed["guest_proof"].encode("utf-8")).hexdigest()

            guest = await _connect_guest(parsed, port)
            assert (await guest.get("/api/guests/view")).status == 200

            # Plain 404 (p8-2 missing) still revokes locally and reports relay_revoked=False.
            relay_state.delete_response = (404, "text/plain", "Not Found")
            revoked = await mac.delete(f"/api/guests/{created['id']}")
            assert revoked.status_code == 200
            assert revoked.json()["revoked"] is True
            assert revoked.json()["relay_revoked"] is False
            await asyncio.wait_for(guest.ended.wait(), timeout=1.0)
            assert (await mac.get("/api/guests")).json() == {"links": []}

            del_req = relay_state.requests[-1]
            assert del_req["method"] == "DELETE"
            assert del_req["path"] == f"/v1/guests/{app.state.config.wormhole_room_id}/{proof_hash}"
            assert del_req["host_auth"] == app.state.relay.host_auth

            # Retrying when relay returns JSON not_found confirms absence.
            relay_state.delete_response = (404, "application/json", '{"status":"not_found"}')
            retry_json = await mac.delete(f"/api/guests/{created['id']}")
            assert retry_json.status_code == 200 and retry_json.json()["relay_revoked"] is True

            # Retrying when relay returns 204 succeeds.
            relay_state.delete_response = (204, "text/plain", "")
            retry_ok = await mac.delete(f"/api/guests/{created['id']}")
            assert retry_ok.status_code == 200 and retry_ok.json()["relay_revoked"] is True

            # Retrying when relay returns 500 keeps local revocation and reports False.
            relay_state.delete_response = (500, "text/plain", "boom")
            retry_err = await mac.delete(f"/api/guests/{created['id']}")
            assert retry_err.status_code == 200 and retry_err.json()["relay_revoked"] is False

            with pytest.raises(Refused):
                await _connect_guest(parsed, port)


async def test_guest_noise_isolation_scope_and_restart_survival(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "restart.db"
    cfg = load_or_create_config()
    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path, config=cfg) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            parsed = _parse_guest_link(created["link"])

            # Wrong token or guest ID inside the encrypted Noise introduction is refused.
            bad_token = await _connect_guest(parsed, port, token="wrong-token")
            with pytest.raises(Left):
                await bad_token.get("/api/guests/view")
            await asyncio.wait_for(bad_token.ended.wait(), timeout=1.0)
            bad_id = await _connect_guest(parsed, port, guest_id="0" * 16)
            with pytest.raises(Left):
                await bad_id.get("/api/guests/view")
            await asyncio.wait_for(bad_id.ended.wait(), timeout=1.0)
            assert not app.state.devices._guests

            guest = await _connect_guest(parsed, port)
            assert (await guest.get("/api/guests/view")).status == 200
            assert app.state.devices.is_guest_connected(parsed["guest_id"])
            assert not app.state.devices._here
            assert not app.state.devices._invitations
            assert not app.state.config.devices
            assert (await mac.get("/api/devices")).json()["devices"] == []

            # Channel scope exposes guest/device_kind/rights without phone.
            guest_conn = app.state.devices._guests[parsed["guest_id"]][0]
            assert guest_conn.scope["guest"] == parsed["guest_id"]
            assert guest_conn.scope["device_kind"] == "guest"
            assert guest_conn.scope["rights"] == "guest"
            assert "phone" not in guest_conn.scope

            # Guest cannot touch any non-guest route or socket.
            for path in (
                "/api/status",
                "/api/sessions",
                f"/api/sessions/{session}",
                "/api/devices/me",
                "/api/guests",
                f"/api/env?session={session}",
                f"/api/files/open?session={session}&path=a.txt",
            ):
                assert (await guest.get(path)).status == 403, path
            for ws_path in (f"/ws/sessions/{session}", "/ws/files", "/ws/events"):
                with pytest.raises(Left, match="4403"):
                    await guest.websocket(ws_path)
            await guest.leave()

        # Restart with the same DB and key: guest reconnects from persisted encrypted PSK.
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path, config=cfg) as (app2, _, port2):
            guest2 = await _connect_guest(parsed, port2)
            assert (await guest2.get("/api/guests/view")).status == 200
            await guest2.leave()

            # Wrong key fails closed without accepting the guest.
            saved_key = os.environ["HYPERGRAVITY_KEEP_KEY"]
            monkeypatch.setenv("HYPERGRAVITY_KEEP_KEY", "11" * 32)
            with pytest.raises(Refused):
                await _connect_guest(parsed, port2)

            # Restore the original key so expiry is tested independently.
            monkeypatch.setenv("HYPERGRAVITY_KEEP_KEY", saved_key)
            expired = (datetime.now(UTC) - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute("UPDATE guest_links SET expires_at = ? WHERE id = ?", (expired, created["id"]))
                conn.commit()
            finally:
                conn.close()
            app2.state.guests._by_id[created["id"]].expires_ts = time.time() - 5
            with pytest.raises(Refused):
                await _connect_guest(parsed, port2)
            assert await app2.state.guests.get_active_guest(created["id"]) is None


async def test_guest_view_and_changes_call_nets_begin_and_scrub(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    custom_secret = "alpha_bravo_charlie_987654"
    inline_secret = "sk-live-secretvalue123456789"
    email = "owner@example.com"
    (project / ".env").write_text(f"CUSTOM_SECRET={custom_secret}\n", encoding="utf-8")
    (project / "app.py").write_text("value = 'initial'\n", encoding="utf-8")
    _init_git_repo(project)
    (project / "app.py").write_text(f"value = '{custom_secret}'\nother = '{inline_secret}'\n", encoding="utf-8")
    (project / ".env").write_text(f"CUSTOM_SECRET={custom_secret}\nNEW_API_KEY=beta_delta_999999\n", encoding="utf-8")
    (project / "credentials.json").write_text('{"api_key":"topsecret999"}\n', encoding="utf-8")

    db_path = tmp_path / "scrub.db"
    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
            await app.state.db.update_session(
                session,
                title=f"Fix {custom_secret}",
                current_focus=f"Contact {email}",
                plan_steps=[PlanStep(title=f"Check {custom_secret}", status="pending")],
            )
            await app.state.db.add_message(
                ChatMessage(
                    id="m-user",
                    session_id=session,
                    role="user",
                    content=f"Use {custom_secret}, {inline_secret}, and {email}",
                    image_data_urls=["data:image/png;base64,AAAA"],
                    created_at=utc_now(),
                    by_hand=[str(project / ".env")],
                )
            )
            await app.state.db.add_message(
                ChatMessage(
                    id="m-assistant",
                    session_id=session,
                    role="assistant",
                    content=f"Saw {custom_secret}",
                    reasoning_content=f"Secret is {custom_secret}",
                    tool_calls=[
                        ToolCallItem(
                            id="tc-secret",
                            name="read_file",
                            arguments_json=json.dumps({"path": ".env"}),
                            status="completed",
                            diff_preview=custom_secret,
                            output=f"CUSTOM_VAR={custom_secret}",
                        ),
                        ToolCallItem(
                            id="tc-cmd",
                            name="run_command",
                            arguments_json=json.dumps({"command": "cat .env"}),
                            status="completed",
                            output=f"CUSTOM_VAR={custom_secret}",
                        ),
                        ToolCallItem(
                            id="tc-plain",
                            name="read_file",
                            arguments_json=json.dumps({"path": "app.py"}),
                            status="completed",
                            output=f"token={inline_secret} and {custom_secret}",
                        ),
                        ToolCallItem(
                            id="tc-shell-semi",
                            name="run_command",
                            arguments_json=json.dumps({"command": "cat .env; echo ok"}),
                            status="completed",
                            output="DB_PASS=secretpassword\n",
                        ),
                        ToolCallItem(
                            id="tc-shell-redir",
                            name="run_command",
                            arguments_json=json.dumps({"command": "cat<.env"}),
                            status="completed",
                            output="DB_PASS=secretpassword\n",
                        ),
                        ToolCallItem(
                            id="tc-shell-pipe",
                            name="run_command",
                            arguments_json=json.dumps({"command": "cat .env|head"}),
                            status="completed",
                            output="DB_PASS=secretpassword\n",
                        ),
                        ToolCallItem(
                            id="tc-shell-cred",
                            name="run_command",
                            arguments_json=json.dumps({"command": "cat sub/credentials.json; true"}),
                            status="completed",
                            output="DB_PASS=secretpassword\n",
                        ),
                        ToolCallItem(
                            id="tc-search-env",
                            name="search_files",
                            arguments_json=json.dumps({"query": "DB_PASS", "glob": ".env*"}),
                            status="completed",
                            output="DB_PASS=secretpassword\n",
                        ),
                        ToolCallItem(
                            id="tc-bad-read",
                            name="read_file",
                            arguments_json="{bad",
                            status="completed",
                            output="DB_PASS=secretpassword\n",
                        ),
                        ToolCallItem(
                            id="tc-bad-cmd",
                            name="run_command",
                            arguments_json="{bad",
                            status="completed",
                            output="DB_PASS=secretpassword\n",
                        ),
                        ToolCallItem(
                            id="tc-search-benign",
                            name="search_files",
                            arguments_json=json.dumps({"query": "hello", "glob": "*.py"}),
                            status="completed",
                            output="app.py:1: hello",
                        ),
                    ],
                    created_at=utc_now(),
                )
            )

            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            parsed = _parse_guest_link(created["link"])
            guest = await _connect_guest(parsed, port)

            # Simulate post-restart state where agent.nets has not scanned the workspace yet.
            app.state.agent.nets.forget(session)
            assert not app.state.agent.nets.knows(session)

            view_res = await guest.get("/api/guests/view")
            assert view_res.status == 200
            assert app.state.agent.nets.knows(session)
            view_text = view_res.body.decode("utf-8")
            for leaked in (
                custom_secret,
                inline_secret,
                email,
                "beta_delta_999999",
                "secretpassword",
                "data:image/png",
                str(project),
            ):
                assert leaked not in view_text, leaked

            view = view_res.json()
            assert "workspace_path" not in view["session"]
            assert "copy_of" not in view["session"]
            user_msg, assistant_msg = view["messages"]
            assert "image_data_urls" not in user_msg and "by_hand" not in user_msg
            assert user_msg["role"] == "user" and custom_secret not in user_msg["content"]
            by_id = {tc["id"]: tc for tc in assistant_msg["tool_calls"]}
            for hidden_id in (
                "tc-secret",
                "tc-cmd",
                "tc-shell-semi",
                "tc-shell-redir",
                "tc-shell-pipe",
                "tc-shell-cred",
                "tc-search-env",
                "tc-bad-read",
                "tc-bad-cmd",
            ):
                assert by_id[hidden_id]["arguments_json"] == "{}", hidden_id
                assert by_id[hidden_id]["output"] is None, hidden_id
                assert by_id[hidden_id]["diff_preview"] is None, hidden_id
            assert json.loads(by_id["tc-plain"]["arguments_json"]) == {"path": "app.py"}
            assert custom_secret not in by_id["tc-plain"]["output"]
            assert inline_secret not in by_id["tc-plain"]["output"]
            assert json.loads(by_id["tc-search-benign"]["arguments_json"]) == {
                "query": "hello",
                "glob": "*.py",
            }
            assert by_id["tc-search-benign"]["output"] == "app.py:1: hello"

            # Forget again to confirm /changes also runs agent.nets.begin() independently.
            app.state.agent.nets.forget(session)
            assert not app.state.agent.nets.knows(session)
            changes_res = await guest.get("/api/guests/changes")
            assert changes_res.status == 200
            assert app.state.agent.nets.knows(session)
            changes_text = changes_res.body.decode("utf-8")
            for leaked in (custom_secret, inline_secret, "beta_delta_999999", "topsecret999"):
                assert leaked not in changes_text, leaked
            paths = [entry["path"] for entry in changes_res.json()["files"]]
            assert "app.py" in paths
            assert ".env" not in paths
            assert "credentials.json" not in paths
            await guest.leave()


async def test_suggestions_limits_isolation_and_review(tmp_path: Path) -> None:
    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            accept_calls: list[tuple[str, str]] = []

            async def fake_send(target_sid: str, content: str) -> None:
                accept_calls.append((target_sid, content))
                await app.state.agent.broadcaster.broadcast(
                    target_sid,
                    {
                        "type": "message_created",
                        "message": {
                            "id": "m-accepted",
                            "session_id": target_sid,
                            "role": "user",
                            "content": content,
                            "created_at": utc_now(),
                        },
                    },
                )

            app.state.agent.handle_user_message = fake_send
            app.state.agent.is_running = lambda sid: False

            _, look = await _pair_with(mac, port, rights="look")
            _, answer = await _pair_with(mac, port, rights="answer")
            _, full = await _pair_with(mac, port, rights="all")

            first = (await full.request("POST", "/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            second = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Pat"})).json()
            guest1 = await _connect_guest(_parse_guest_link(first["link"]), port, name="Sam")
            guest2 = await _connect_guest(_parse_guest_link(second["link"]), port, name="Pat")

            assert (await look.get("/api/guests")).status == 200
            assert (await look.request("POST", "/api/guests", json={"session_id": session, "ttl": "day"})).status == 403
            assert (await look.request("DELETE", f"/api/guests/{first['id']}")).status == 403

            assert (await guest1.request("POST", "/api/guests/suggest", json={"text": "   "})).status == 400
            assert (await guest1.request("POST", "/api/guests/suggest", json={"text": "x" * (MAX_SUGGESTION_CHARS + 1)})).status == 422

            sent_ids: list[str] = []
            for idx in range(SUGGESTIONS_PER_MINUTE):
                res = await guest1.request("POST", "/api/guests/suggest", json={"text": f"Suggestion {idx}"})
                assert res.status == 200
                sent_ids.append(res.json()["suggestion"]["id"])
            limited = await guest1.request("POST", "/api/guests/suggest", json={"text": "One too many"})
            assert limited.status == 429
            assert int(limited.headers["retry-after"]) >= 1

            # Suggestions never run on arrival and remain isolated between guest links.
            assert accept_calls == []
            assert (await guest2.get("/api/guests/view")).json()["suggestions"] == []
            assert len((await guest1.get("/api/guests/view")).json()["suggestions"]) == SUGGESTIONS_PER_MINUTE

            session_detail = (await mac.get(f"/api/sessions/{session}")).json()
            assert len(session_detail["suggestions"]) == SUGGESTIONS_PER_MINUTE

            # Look cannot review; answer can dismiss only; all can accept when idle.
            first_sid, second_sid = sent_ids[0], sent_ids[1]
            assert (await look.request("POST", f"/api/sessions/{session}/suggestions/{first_sid}", json={"action": "dismiss"})).status == 403
            assert (await answer.request("POST", f"/api/sessions/{session}/suggestions/{first_sid}", json={"action": "accept"})).status == 403

            dismiss = await answer.request("POST", f"/api/sessions/{session}/suggestions/{first_sid}", json={"action": "dismiss"})
            assert dismiss.status == 200 and dismiss.json()["suggestion"]["status"] == "dismissed"
            assert accept_calls == []

            # Accepting while the session is busy returns 409 and keeps the suggestion pending.
            app.state.agent.is_running = lambda sid: True
            busy = await full.request("POST", f"/api/sessions/{session}/suggestions/{second_sid}", json={"action": "accept"})
            assert busy.status == 409
            pending_ids = [s["id"] for s in (await mac.get(f"/api/sessions/{session}")).json()["suggestions"]]
            assert second_sid in pending_ids

            app.state.agent.is_running = lambda sid: False
            accept = await full.request("POST", f"/api/sessions/{session}/suggestions/{second_sid}", json={"action": "accept"})
            assert accept.status == 200 and accept.json()["suggestion"]["status"] == "accepted"
            assert accept_calls == [(session, "Suggestion 1")]

            # Repeating a resolved suggestion returns 409.
            again = await full.request("POST", f"/api/sessions/{session}/suggestions/{second_sid}", json={"action": "dismiss"})
            assert again.status == 409

            await look.leave()
            await answer.leave()
            await full.leave()
            await guest1.leave()
            await guest2.leave()


async def test_ws_guest_filters_scrubs_and_closes_on_revoke(tmp_path: Path) -> None:
    project = tmp_path / "wsproj"
    project.mkdir()
    secret = "gamma_delta_epsilon_555444"
    (project / ".env").write_text(f"APP_SECRET={secret}\n", encoding="utf-8")

    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(project)})).json()["id"]
            app.state.agent.handle_user_message = AsyncMock()
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            other = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Pat"})).json()
            gid = created["id"]

            guest = await _connect_guest(_parse_guest_link(created["link"]), port, name="Sam")
            live = await guest.websocket("/ws/guest")
            assert app.state.agent.nets.knows(session)
            await live.send_json({"type": "ping"})
            assert await live.receive_json() == {"type": "pong"}

            await live.send_json({"type": "send_message", "content": "run something"})
            assert await live.receive_json() == {"type": "error", "message": words.GUEST_NO_ACCESS}
            app.state.agent.handle_user_message.assert_not_awaited()

            # Private events and other guests' suggestions are dropped.
            app.state.guests.hear(session, {"type": "approval_requested", "command": secret})
            app.state.guests.hear(session, {"type": "question_requested", "question": secret})
            app.state.guests.hear(session, {"type": "steer_queued", "steer": {"content": secret}})
            app.state.guests.hear(session, {"type": "tool_draft", "text": secret})
            app.state.guests.hear(
                session,
                {
                    "type": "guest_suggestion_created",
                    "suggestion": {"id": "s-other", "guest_id": other["id"], "label": "Pat", "text": "private", "status": "pending", "created_at": utc_now()},
                },
            )

            # Allowed events are scrubbed, including role=="user", work_updated, and split deltas.
            app.state.guests.hear(session, {"type": "content_delta", "message_id": "m1", "delta": f"key={secret}"})
            app.state.guests.hear(session, {"type": "turn_completed"})
            msg = await live.receive_json()
            assert msg["type"] == "content_delta" and secret not in msg["delta"]
            assert (await live.receive_json()) == {"type": "turn_completed"}

            app.state.guests.hear(session, {"type": "content_delta", "message_id": "m-email", "delta": "Contact owner@"})
            email_part_1 = await live.receive_json()
            assert email_part_1 == {"type": "content_delta", "message_id": "m-email", "delta": "Contact "}
            app.state.guests.hear(session, {"type": "content_delta", "message_id": "m-email", "delta": "example.com for help "})
            email_part_2 = await live.receive_json()
            assert email_part_2 == {"type": "content_delta", "message_id": "m-email", "delta": "... for help "}

            app.state.guests.hear(session, {"type": "content_delta", "message_id": "m-tok", "delta": "sk-"})
            app.state.guests.hear(session, {"type": "content_delta", "message_id": "m-tok", "delta": "live-abc123def456"})
            app.state.guests.hear(
                session,
                {"type": "message_completed", "message": {"id": "m-tok", "role": "assistant", "content": "sk-live-abc123def456", "created_at": utc_now()}},
            )
            tok_delta = await live.receive_json()
            assert tok_delta == {"type": "content_delta", "message_id": "m-tok", "delta": "..."}
            tok_done = await live.receive_json()
            assert tok_done["type"] == "message_completed" and "sk-live-abc123def456" not in tok_done["message"]["content"]

            app.state.guests.hear(
                session,
                {"type": "message_created", "message": {"id": "m2", "role": "user", "content": f"user {secret}", "image_data_urls": ["x"], "created_at": utc_now()}},
            )
            msg2 = await live.receive_json()
            assert msg2["type"] == "message_created"
            assert secret not in msg2["message"]["content"]
            assert "image_data_urls" not in msg2["message"]

            app.state.guests.hear(
                session,
                {"type": "work_updated", "work": {"state": "working", "why": f"reading {secret}", "line": "Working", "by_hand": [".env"]}},
            )
            msg3 = await live.receive_json()
            assert msg3["type"] == "work_updated"
            assert secret not in msg3["work"]["why"]
            assert "by_hand" not in msg3["work"]

            app.state.guests.hear(
                session,
                {
                    "type": "guest_suggestion_created",
                    "suggestion": {"id": "s-own", "guest_id": gid, "label": "Sam", "text": f"try {secret}", "status": "pending", "created_at": utc_now()},
                },
            )
            msg4 = await live.receive_json()
            assert msg4["type"] == "guest_suggestion_created"
            assert msg4["suggestion"]["id"] == "s-own"
            assert secret not in msg4["suggestion"]["text"]

            # Direct check that revoking closes live WS sockets with code 4403 and drops the Noise line.
            fake_ws = AsyncMock()
            app.state.guests.connect_socket(gid, session, fake_ws)
            assert (await mac.delete(f"/api/guests/{gid}")).status_code == 200
            fake_ws.close.assert_awaited_once_with(code=4403)
            with pytest.raises(Left):
                await live.receive_json()
            await asyncio.wait_for(guest.ended.wait(), timeout=1.0)
            assert not app.state.guests._sockets_by_guest


async def test_ws_guest_overflow_and_unguarded_close_tasks(tmp_path: Path) -> None:
    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            gid = created["id"]

            guest = await _connect_guest(_parse_guest_link(created["link"]), port, name="Sam")
            live = await guest.websocket("/ws/guest")
            (sub,) = list(app.state.guests._sockets_by_guest[gid])
            gate = asyncio.Event()

            async def stalled_send(_: Any) -> None:
                await gate.wait()

            sub.ws.send_json = stalled_send  # type: ignore[method-assign]
            sub.queue.put_nowait({"type": "pong"})
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            while not sub.queue.full():
                sub.queue.put_nowait({"type": "pong"})
            await live.send_json({"type": "ping"})
            with pytest.raises(Left, match="1013"):
                await live.receive_json()
            gate.set()
            assert gid not in app.state.guests._sockets_by_guest
            await guest.leave()

            # Expired socket whose close raises leaves no unretrieved background task error.
            broken_ws = AsyncMock()
            broken_ws.close.side_effect = RuntimeError("already closed")
            app.state.guests.connect_socket(gid, session, broken_ws)
            app.state.guests._by_id[gid].expires_ts = time.time() - 1
            app.state.guests.hear(session, {"type": "turn_completed"})
            await asyncio.gather(*list(app.state.guests._cleanup_tasks))
            assert gid not in app.state.guests._sockets_by_guest


async def test_accept_refused_while_stopping_or_on_failure(tmp_path: Path) -> None:
    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            guest = await _connect_guest(_parse_guest_link(created["link"]), port, name="Sam")
            sid = (await guest.request("POST", "/api/guests/suggest", json={"text": "Try this"})).json()["suggestion"]["id"]

            # Real AgentRunner with stopping_run_id set while is_running() is False.
            rt = app.state.agent._rt(session)
            rt.active_run_id = None
            rt.active_task = None
            rt.stopping_run_id = "stopping-1"
            assert not app.state.agent.is_running(session)
            refused = await mac.post(f"/api/sessions/{session}/suggestions/{sid}", json={"action": "accept"})
            assert refused.status_code == 409
            (pending,) = (await mac.get(f"/api/sessions/{session}")).json()["suggestions"]
            assert pending["id"] == sid and pending["status"] == "pending" and pending["resolved_at"] is None
            rt.stopping_run_id = None

            # Simulated race where handle_user_message emits a refusal error and returns.
            async def race_refuse(target_sid: str, _: str) -> None:
                await app.state.agent.broadcaster.broadcast(
                    target_sid,
                    {"type": "error", "message": "Session is stopping. Try again in a moment."},
                )

            app.state.agent.handle_user_message = race_refuse
            raced = await mac.post(f"/api/sessions/{session}/suggestions/{sid}", json={"action": "accept"})
            assert raced.status_code == 409
            (pending_after_race,) = (await mac.get(f"/api/sessions/{session}")).json()["suggestions"]
            assert pending_after_race["status"] == "pending" and pending_after_race["resolved_at"] is None

            # Exception before message_created reverts the suggestion back to pending.
            async def boom(_: str, __: str) -> None:
                raise RuntimeError("boom")

            app.state.agent.handle_user_message = boom
            with pytest.raises(RuntimeError, match="boom"):
                await app.state.guests.review_suggestion(
                    session_id=session, suggestion_id=sid, action="accept"
                )
            (pending_after_err,) = (await mac.get(f"/api/sessions/{session}")).json()["suggestions"]
            assert pending_after_err["status"] == "pending" and pending_after_err["resolved_at"] is None
            await guest.leave()


async def test_startup_purge_revokes_guest_proof_for_soft_deleted_session(tmp_path: Path) -> None:
    db_path = tmp_path / "startup_purge.db"
    cfg = load_or_create_config()
    with _mock_relay_http() as (relay_url, relay_state):
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path, config=cfg) as (_, mac, _):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day"})).json()
            parsed = _parse_guest_link(created["link"])
            proof_hash = hashlib.sha256(parsed["guest_proof"].encode("utf-8")).hexdigest()
            assert (await mac.delete(f"/api/sessions/{session}?undo=true")).status_code == 200

        relay_state.requests.clear()
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path, config=cfg) as (app, _, _):
            if app.state.guests._cleanup_tasks:
                await asyncio.gather(*list(app.state.guests._cleanup_tasks))
            deletes = [r for r in relay_state.requests if r["method"] == "DELETE"]
            assert len(deletes) == 1
            assert deletes[0]["path"] == f"/v1/guests/{cfg.wormhole_room_id}/{proof_hash}"


async def test_create_link_revokes_on_schema_error_cancel_and_soft_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _mock_relay_http() as (relay_url, relay_state):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, _):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]

            with monkeypatch.context() as mp:
                async def fail_schema() -> None:
                    raise OSError("disk full")

                mp.setattr(app.state.guests, "ensure_schema", fail_schema)
                with pytest.raises(OSError, match="disk full"):
                    await app.state.guests.create_link(session_id=session, ttl="day")
                assert relay_state.requests[-1]["method"] == "DELETE"
                assert not app.state.guests._by_id

                async def cancel_schema() -> None:
                    raise asyncio.CancelledError

                mp.setattr(app.state.guests, "ensure_schema", cancel_schema)
                with pytest.raises(asyncio.CancelledError):
                    await app.state.guests.create_link(session_id=session, ttl="day")
                assert relay_state.requests[-1]["method"] == "DELETE"
                assert not app.state.guests._by_id
            orig_register = app.state.relay.register_guest_proof
            revoked_hashes: list[str] = []

            async def soft_delete_during_register(proof_hash: str, *, expires_at: int) -> str:
                status = await orig_register(proof_hash, expires_at=expires_at)
                await app.state.db.soft_delete_session(session, utc_now())
                return status

            async def track_revoke(proof_hash: str) -> bool:
                revoked_hashes.append(proof_hash)
                return True

            monkeypatch.setattr(app.state.relay, "register_guest_proof", soft_delete_during_register)
            monkeypatch.setattr(app.state.relay, "revoke_guest_proof", track_revoke)
            with pytest.raises(GuestError) as exc:
                await app.state.guests.create_link(session_id=session, ttl="day")
            assert exc.value.status_code == 404
            assert len(revoked_hashes) == 1
            assert not app.state.guests._by_id


async def test_keychain_access_stays_off_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = ServerConfig(token="t" * 32, default_workspace=str(tmp_path), wormhole_url="http://127.0.0.1:9")
    db = Database(tmp_path / "kc.db")
    await db.init()
    session = await db.create_session(title="KC test", workspace_path=str(tmp_path), model_id="default")
    devices = Devices(cfg)

    class StubRelay:
        url = "http://127.0.0.1:9"

        async def register_guest_proof(self, proof_hash: str, *, expires_at: int) -> str:
            return "registered"

        async def revoke_guest_proof(self, proof_hash: str) -> bool:
            return True

    key_bytes = bytes.fromhex("22" * 32)
    loop_thread = threading.get_ident()
    calls: list[tuple[bool, int]] = []

    def fake_key(*, create: bool = True) -> bytes:
        calls.append((create, threading.get_ident()))
        return key_bytes

    monkeypatch.delenv("HYPERGRAVITY_KEEP_KEY", raising=False)
    monkeypatch.delenv("HYPERGRAVITY_DB", raising=False)
    monkeypatch.delenv("HYPERGRAVITY_CONFIG", raising=False)
    monkeypatch.setattr(guests_module, "key_of_this_mac", fake_key)

    guests = Guests(db=db, config=cfg, devices=devices, relay=StubRelay(), agent=AsyncMock(), work=AsyncMock())
    created = await guests.create_link(session_id=session.id, ttl="day", label="Sam")
    assert len(calls) == 1 and calls[0][0] is True and calls[0][1] != loop_thread

    sid_bytes = next(iter(guests._by_secret_id))
    assert guests.check_secret_id(sid_bytes) is not None
    assert len(calls) == 1

    # Reloading after restart warms the cached key off the event loop too.
    calls.clear()
    reloaded = Guests(db=db, config=cfg, devices=Devices(cfg), relay=StubRelay(), agent=AsyncMock(), work=AsyncMock())
    await reloaded.start()
    assert len(calls) == 1 and calls[0][0] is False and calls[0][1] != loop_thread
    assert reloaded.check_secret_id(sid_bytes) is not None
    assert len(calls) == 1
    assert created["id"] in reloaded._by_id


async def test_relay_keeps_known_guests_out_of_client_cap(tmp_path: Path) -> None:
    cfg = load_or_create_config()
    devices = Devices(cfg)
    relay = Relay(app=AsyncMock(), devices=devices, config=cfg, url="http://127.0.0.1:1")

    # Case 1: 13 known clients + 3 known guests -> no eviction when a new peer arrives.
    evicted: list[str] = []
    for i in range(MAX_PEERS - 3):
        phone = Phone.__new__(Phone)
        phone.device = f"client{i:02d}"
        phone.end = lambda name=f"c-{i}": evicted.append(name)  # type: ignore[method-assign]
        relay.phones[f"c-{i}"] = phone
    for i in range(3):
        guest = Phone.__new__(Phone)
        guest.device = f"{GUEST_PREFIX}g{i}"
        guest.end = lambda name=f"g-{i}": evicted.append(name)  # type: ignore[method-assign]
        relay.phones[f"g-{i}"] = guest

    relay.came("new-peer", "AAAA")
    assert evicted == []

    # Case 2: 16 known clients + incoming guest/unintroduced peer -> never evicts a paired client.
    relay.phones.clear()
    evicted.clear()
    for i in range(MAX_PEERS):
        phone = Phone.__new__(Phone)
        phone.device = f"client{i:02d}"
        phone.end = lambda name=f"c-{i}": evicted.append(name)  # type: ignore[method-assign]
        relay.phones[f"c-{i}"] = phone

    relay.came("incoming-guest", "AAAA")
    assert evicted == []
    assert "incoming-guest" not in relay.phones

    # Case 3: 1 known client + 15 waiting strangers -> evicts the oldest waiting stranger only.
    relay.phones.clear()
    evicted.clear()
    known = Phone.__new__(Phone)
    known.device = "client00"
    known.end = lambda: evicted.append("known")  # type: ignore[method-assign]
    relay.phones["known"] = known
    for i in range(MAX_PEERS - 1):
        waiting = Phone.__new__(Phone)
        waiting.device = ""
        waiting.end = lambda name=f"w-{i}": (evicted.append(name), relay.phones.pop(name, None))  # type: ignore[method-assign]
        relay.phones[f"w-{i}"] = waiting

    relay.came("new-stranger", "AAAA")
    assert evicted == ["w-0"]
    assert "known" in relay.phones


async def test_deleting_session_cleans_up_guest_link(tmp_path: Path) -> None:
    with _mock_relay_http() as (relay_url, relay_state):
        async with _running_helper(tmp_path, relay_url=relay_url) as (_, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day"})).json()
            parsed = _parse_guest_link(created["link"])
            guest = await _connect_guest(parsed, port)
            assert (await guest.get("/api/guests/view")).status == 200

            assert (await mac.delete(f"/api/sessions/{session}")).status_code == 200
            await asyncio.wait_for(guest.ended.wait(), timeout=1.0)
            assert (await mac.get("/api/guests")).json() == {"links": []}
            assert relay_state.requests[-1]["method"] == "DELETE"


async def test_relay_rejects_non_integer_expiry_and_mock_matches_relay(tmp_path: Path) -> None:
    cfg = load_or_create_config()
    with _mock_relay_http() as (relay_url, relay_state):
        relay = Relay(app=AsyncMock(), devices=Devices(cfg), config=cfg, url=relay_url)
        proof_hash = "ab" * 32
        with pytest.raises(ValueError, match="expiry"):
            await relay.register_guest_proof(proof_hash, expires_at="2026-12-27T00:00:00Z")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="expiry"):
            await relay.register_guest_proof(proof_hash, expires_at=True)  # type: ignore[arg-type]
        assert relay_state.requests == []

        async with httpx.AsyncClient() as client:
            bad = await client.post(
                f"{relay_url}/v1/guests/{cfg.wormhole_room_id}",
                json={"proof_hash": proof_hash, "expires_at": "2026-12-27T00:00:00Z"},
            )
            assert bad.status_code == 400 and bad.json() == {"status": "invalid_expiry"}
        assert await relay.register_guest_proof(proof_hash, expires_at=int(time.time()) + 3600) == "registered"


async def test_accept_reverts_for_phone_session_other_errors_and_silent_return(tmp_path: Path) -> None:
    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            guest = await _connect_guest(_parse_guest_link(created["link"]), port, name="Sam")
            sid = (await guest.request("POST", "/api/guests/suggest", json={"text": "Try this"})).json()["suggestion"]["id"]

            # Phone-imported read-only session rejects before calling agent and keeps suggestion pending.
            await app.state.db.update_session(session, agent_id="phone")
            phone_res = await mac.post(f"/api/sessions/{session}/suggestions/{sid}", json={"action": "accept"})
            assert phone_res.status_code == 409
            assert phone_res.json()["detail"] == words.PHONE_SESSION_READ_ONLY
            (pending,) = (await mac.get(f"/api/sessions/{session}")).json()["suggestions"]
            assert pending["status"] == "pending" and pending["resolved_at"] is None
            await app.state.db.update_session(session, agent_id="local")

            # Any error event emitted before message_created reverts the suggestion.
            async def git_error(target_sid: str, _: str) -> None:
                await app.state.agent.broadcaster.broadcast(
                    target_sid, {"type": "error", "message": "Could not prepare copy."}
                )

            app.state.agent.handle_user_message = git_error
            err_res = await mac.post(f"/api/sessions/{session}/suggestions/{sid}", json={"action": "accept"})
            assert err_res.status_code == 409
            assert err_res.json()["detail"] == "Could not prepare copy."
            (pending_err,) = (await mac.get(f"/api/sessions/{session}")).json()["suggestions"]
            assert pending_err["status"] == "pending" and pending_err["resolved_at"] is None

            # Silent early return without message_created reverts the suggestion.
            async def silent_return(_: str, __: str) -> None:
                return

            app.state.agent.handle_user_message = silent_return
            silent_res = await mac.post(f"/api/sessions/{session}/suggestions/{sid}", json={"action": "accept"})
            assert silent_res.status_code == 409
            (pending_silent,) = (await mac.get(f"/api/sessions/{session}")).json()["suggestions"]
            assert pending_silent["status"] == "pending" and pending_silent["resolved_at"] is None

            # Silent return after session deletion reverts and returns 404.
            async def delete_then_return(target_sid: str, _: str) -> None:
                await app.state.db.soft_delete_session(target_sid, utc_now())

            app.state.agent.handle_user_message = delete_then_return
            gone_res = await mac.post(f"/api/sessions/{session}/suggestions/{sid}", json={"action": "accept"})
            assert gone_res.status_code == 404
            rows = await app.state.guests.list_suggestions(session, include_resolved=True)
            assert len(rows) == 1 and rows[0]["status"] == "pending" and rows[0]["resolved_at"] is None
            await guest.leave()


async def test_relay_role_guest_uses_separate_pool() -> None:
    cfg = load_or_create_config()
    devices = Devices(cfg)
    relay = Relay(app=AsyncMock(), devices=devices, config=cfg, url="http://127.0.0.1:1")
    guest_secret = bytes(range(32))
    devices.guest_check = lambda payload: ("g-test", guest_secret)
    hello_b64 = base64.b64encode(
        Keys(decode_key(devices.public_key), guest_secret).greet().hello
    ).decode("ascii")

    # 15 known clients + 1 unintroduced client + incoming role="guest" -> never evicts the waiting client.
    evicted: list[str] = []
    for i in range(MAX_PEERS - 1):
        phone = Phone.__new__(Phone)
        phone.device = f"client{i:02d}"
        phone.end = lambda name=f"c-{i}": evicted.append(name)  # type: ignore[method-assign]
        relay.phones[f"c-{i}"] = phone
    waiting_client = Phone.__new__(Phone)
    waiting_client.device = ""
    waiting_client.end = lambda: evicted.append("waiting-client")  # type: ignore[method-assign]
    relay.phones["waiting-client"] = waiting_client

    relay._heard(
        json.dumps(
            {
                "type": "wormhole_frame",
                "role": "guest",
                "peer_id": "g-via-heard",
                "envelope": hello_b64,
            }
        )
    )
    assert evicted == []
    assert "waiting-client" in relay.phones
    assert "g-via-heard" in relay.phones and "g-via-heard" in relay._guest_peers
    # Existing guest peer cannot switch to client role.
    existing_guest = relay.phones["g-via-heard"]
    seen_packets: list[bytes] = []
    existing_guest.receive = lambda pkt: seen_packets.append(pkt)  # type: ignore[method-assign]
    relay._heard(
        json.dumps(
            {
                "type": "wormhole_frame",
                "role": "client",
                "peer_id": "g-via-heard",
                "envelope": hello_b64,
            }
        )
    )
    assert seen_packets == []
    relay.left("g-via-heard")
    assert "g-via-heard" not in relay._guest_peers

    # 16 known clients + 0 guests -> role="guest" is accepted into the guest pool.
    relay.phones.clear()
    evicted.clear()
    for i in range(MAX_PEERS):
        phone = Phone.__new__(Phone)
        phone.device = f"client{i:02d}"
        phone.end = lambda name=f"c-{i}": evicted.append(name)  # type: ignore[method-assign]
        relay.phones[f"c-{i}"] = phone

    relay.came("guest-1", hello_b64, role="guest")
    assert evicted == []
    assert "guest-1" in relay.phones and "guest-1" in relay._guest_peers
    relay.left("guest-1")

    # 8 known guests -> 9th role="guest" is dropped without evicting any guest or client.
    relay._guest_peers.clear()
    relay.phones.pop("guest-1", None)
    for i in range(MAX_TOTAL_GUEST_CONNECTIONS):
        guest = Phone.__new__(Phone)
        guest.device = f"{GUEST_PREFIX}g{i}"
        guest.end = lambda name=f"g-{i}": evicted.append(name)  # type: ignore[method-assign]
        relay.phones[f"g-{i}"] = guest
        relay._guest_peers.add(f"g-{i}")

    relay.came("guest-overflow", hello_b64, role="guest")
    assert evicted == []
    assert "guest-overflow" not in relay.phones

    # 7 known guests + 1 unintroduced guest -> evicts only the oldest unintroduced guest.
    relay.phones.pop("g-0", None)
    relay._guest_peers.discard("g-0")
    waiting_guest = Phone.__new__(Phone)
    waiting_guest.device = ""
    waiting_guest.end = lambda: (evicted.append("wg"), relay.phones.pop("wg", None))  # type: ignore[method-assign]
    relay.phones["wg"] = waiting_guest
    relay._guest_peers.add("wg")
    relay.came("guest-new", hello_b64, role="guest")
    assert evicted == ["wg"]
    assert "guest-new" in relay.phones and "guest-new" in relay._guest_peers
    relay.left("guest-new")


async def test_prepare_nets_loads_sibling_project_and_readonly_repos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapper = tmp_path / "wrapper"
    sibling = tmp_path / "sibling"
    project_dir = tmp_path / "project"
    ro_repo = wrapper / "readonly"
    for folder in (wrapper, sibling, project_dir, ro_repo):
        folder.mkdir(parents=True)
    for repo in (sibling, project_dir, ro_repo):
        (repo / "note.txt").write_text("ok\n", encoding="utf-8")
        _init_git_repo(repo)
    sib_secret = "amberbreezecobaltdriftxx"
    proj_secret = "fablegroveharborivoryjet"
    ro_secret = "meadowquartzsilvertopazx"
    (sibling / ".env").write_text(f"SIB_KEY={sib_secret}\n", encoding="utf-8")
    (project_dir / ".env").write_text(f"PROJ_KEY={proj_secret}\n", encoding="utf-8")
    (ro_repo / ".env").write_text(f"RO_KEY={ro_secret}\n", encoding="utf-8")
    exclude_path = ro_repo / ".git" / "info" / "exclude"
    exclude_before = exclude_path.read_bytes()

    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(wrapper)})).json()["id"]
            app.state.work._records[session] = WorkRecord(
                folder=str(wrapper),
                project=str(project_dir),
                repos=[
                    RepoRecord(
                        id="r-sib",
                        name="sibling",
                        rel_path="sibling",
                        path=str(sibling),
                        kind="git",
                        folder=str(sibling),
                    ),
                    RepoRecord(
                        id="r-ro",
                        name="readonly",
                        rel_path="readonly",
                        path=str(ro_repo),
                        kind="git",
                        folder=str(ro_repo),
                        read_only=True,
                    ),
                ],
            )
            await app.state.db.add_message(
                ChatMessage(
                    id="m-multi",
                    session_id=session,
                    role="user",
                    content=f"Values: {sib_secret} {proj_secret} {ro_secret}",
                    created_at=utc_now(),
                )
            )
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            guest = await _connect_guest(_parse_guest_link(created["link"]), port, name="Sam")
            app.state.agent.nets.forget(session)

            begin_calls: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
            orig_begin = app.state.agent.nets.begin

            async def spy_begin(sid: str, *folders: str, read_only_folders: Any = ()) -> None:
                begin_calls.append((folders, tuple(read_only_folders)))
                await orig_begin(sid, *folders, read_only_folders=read_only_folders)

            git_ask_paths: list[str] = []
            orig_ask = net_module.ask

            async def spy_ask(folder: str, *args: str) -> Any:
                git_ask_paths.append(os.path.realpath(folder))
                return await orig_ask(folder, *args)

            monkeypatch.setattr(app.state.agent.nets, "begin", spy_begin)
            monkeypatch.setattr(net_module, "ask", spy_ask)

            view = await guest.get("/api/guests/view")
            assert view.status == 200
            text = view.body.decode("utf-8")
            for leaked in (sib_secret, proj_secret, ro_secret):
                assert leaked not in text, leaked
            assert begin_calls
            writable, read_only = begin_calls[-1]
            assert str(sibling) in writable and str(project_dir) in writable
            assert str(ro_repo) in read_only and str(ro_repo) not in writable
            assert os.path.realpath(ro_repo) not in git_ask_paths
            assert exclude_path.read_bytes() == exclude_before

            # prepare_nets fails closed if nets.begin raises.
            async def fail_begin(*args: Any, **kwargs: Any) -> None:
                raise OSError("scan failed")

            monkeypatch.setattr(app.state.agent.nets, "begin", fail_begin)
            sess_obj = await app.state.db.get_session(session)
            assert sess_obj is not None
            with pytest.raises(OSError, match="scan failed"):
                await app.state.guests.prepare_nets(sess_obj)
            await guest.leave()


async def test_pairing_rotate_revokes_guest_links_and_aborts_in_flight_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _mock_relay_http() as (relay_url, relay_state):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, _):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            first = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            first_parsed = _parse_guest_link(first["link"])
            first_proof_hash = hashlib.sha256(first_parsed["guest_proof"].encode("utf-8")).hexdigest()
            old_room_id = app.state.config.wormhole_room_id
            old_host_auth = app.state.relay.host_auth

            rotate_res = await mac.post("/api/pairing/rotate")
            assert rotate_res.status_code == 200
            mac.headers["Authorization"] = f"Bearer {app.state.config.token}"
            assert (await mac.get("/api/guests")).json() == {"links": []}
            assert not app.state.guests._by_id and not app.state.guests._by_secret_id
            deletes = [r for r in relay_state.requests if r["method"] == "DELETE"]
            assert any(
                r["path"] == f"/v1/guests/{old_room_id}/{first_proof_hash}"
                and r["host_auth"] == old_host_auth
                for r in deletes
            )

            # In-flight create_link aborts on rotation and revokes its proof on the old room.
            before_room_id = app.state.config.wormhole_room_id
            before_host_auth = app.state.relay.host_auth
            orig_register = app.state.relay.register_guest_proof
            seen_proof: list[str] = []

            async def rotate_during_register(proof_hash: str, *, expires_at: int) -> str:
                seen_proof.append(proof_hash)
                status = await orig_register(proof_hash, expires_at=expires_at)
                res = await mac.post("/api/pairing/rotate")
                assert res.status_code == 200
                mac.headers["Authorization"] = f"Bearer {app.state.config.token}"
                return status

            monkeypatch.setattr(app.state.relay, "register_guest_proof", rotate_during_register)
            with pytest.raises(GuestError) as exc:
                await app.state.guests.create_link(session_id=session, ttl="day")
            assert exc.value.status_code == 409
            assert exc.value.detail == words.GUEST_PAIRING_ROTATED
            assert (await mac.get("/api/guests")).json() == {"links": []}
            assert not app.state.guests._by_id and not app.state.guests._by_secret_id
            assert len(seen_proof) == 1
            last_delete = [r for r in relay_state.requests if r["method"] == "DELETE"][-1]
            assert last_delete["path"] == f"/v1/guests/{before_room_id}/{seen_proof[0]}"
            assert last_delete["host_auth"] == before_host_auth


async def test_ws_guest_pump_closes_1013_on_send_error_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url) as (app, mac, port):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": "Sam"})).json()
            gid = created["id"]

            # Immediate send_json exception closes the socket with 1013.
            guest = await _connect_guest(_parse_guest_link(created["link"]), port, name="Sam")
            live = await guest.websocket("/ws/guest")
            (sub,) = list(app.state.guests._sockets_by_guest[gid])

            async def boom(_: Any) -> None:
                raise RuntimeError("send failed")

            sub.ws.send_json = boom  # type: ignore[method-assign]
            app.state.guests.hear(session, {"type": "turn_completed"})
            with pytest.raises(Left, match="1013"):
                await asyncio.wait_for(live.receive_json(), timeout=1.0)
            assert gid not in app.state.guests._sockets_by_guest
            await guest.leave()

            # Send timeout closes the socket with 1013 without cancelling itself before close().
            monkeypatch.setattr(guests_module, "_WS_SEND_TIMEOUT_SECONDS", 0.05)
            guest2 = await _connect_guest(_parse_guest_link(created["link"]), port, name="Sam")
            live2 = await guest2.websocket("/ws/guest")
            (sub2,) = list(app.state.guests._sockets_by_guest[gid])
            gate = asyncio.Event()

            async def stalled(_: Any) -> None:
                await gate.wait()

            sub2.ws.send_json = stalled  # type: ignore[method-assign]
            app.state.guests.hear(session, {"type": "turn_completed"})
            with pytest.raises(Left, match="1013"):
                await asyncio.wait_for(live2.receive_json(), timeout=1.0)
            gate.set()
            assert gid not in app.state.guests._sockets_by_guest
            await guest2.leave()


async def test_startup_purge_revokes_concurrently_without_blocking_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "startup_slow.db"
    cfg = load_or_create_config()
    with _mock_relay_http() as (relay_url, _):
        async with _running_helper(tmp_path, relay_url=relay_url, db_path=db_path, config=cfg) as (_, mac, _):
            session = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()["id"]
            for idx in range(10):
                created = (await mac.post("/api/guests", json={"session_id": session, "ttl": "day", "label": f"G{idx}"})).json()
                assert created["relay_registered"] is True
            assert (await mac.delete(f"/api/sessions/{session}?undo=true")).status_code == 200

    gate = asyncio.Event()
    started_revokes: list[str] = []

    async def stalled_revoke(self: Relay, proof_hash: str) -> bool:
        started_revokes.append(proof_hash)
        await gate.wait()
        return True

    monkeypatch.setattr(Relay, "revoke_guest_proof", stalled_revoke)
    # A start that waited for them would take as long as this, and a slow computer needs far less.
    monkeypatch.setattr(guests_module, "_STARTUP_REVOKE_TIMEOUT", 60)
    t0 = time.monotonic()
    async with _running_helper(tmp_path, relay_url="http://127.0.0.1:9", db_path=db_path, config=cfg) as (app, mac, _):
        assert time.monotonic() - t0 < 30
        assert (await mac.get("/api/guests")).status_code == 200
        assert app.state.guests._startup_revoke_tasks
        gate.set()
        await asyncio.gather(*list(app.state.guests._startup_revoke_tasks))
        assert len(started_revokes) == 10
        assert not app.state.guests._startup_revoke_tasks
