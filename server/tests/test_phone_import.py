"""Tests for idempotent phone session import and phone-only session handling."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from hypergravity_server import words
from hypergravity_server.agents import AGENT_NAMES
from hypergravity_server.agents.adapters import ADAPTERS
from hypergravity_server.config import get_config_path, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.main import create_app, dispatch_ws_client_event
from hypergravity_server.rights import route_scopes
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient


async def _wait_for_events(recorder: _Recorder, count: int) -> None:
    for _ in range(50):
        if len(recorder.events) >= count:
            return
        await asyncio.sleep(0.01)


def _sample_payload(**overrides: Any) -> dict[str, Any]:
    session: dict[str, Any] = {
        "client_session_id": "7f3c8e12-0001",
        "title": "Retry timeout summary",
        "model_id": "apple-foundation",
        "model_label": "Apple’s model on iPhone",
        "created_at": "2026-12-26T08:02:11Z",
        "updated_at": "2026-12-26T08:04:00Z",
        "messages": [
            {
                "client_message_id": "m-1",
                "role": "user",
                "content": "Summarize these three timeout lines.",
                "created_at": "2026-12-26T08:02:11Z",
            },
            {
                "client_message_id": "m-2",
                "role": "assistant",
                "content": "The timeout happens before the first retry.",
                "created_at": "2026-12-26T08:04:00Z",
            },
        ],
    }
    session.update(overrides)
    return {"sessions": [session]}


class _Recorder:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.events.append(payload)


@asynccontextmanager
async def _helper(
    tmp_path: Path,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, int, MockLMStudioClient]]:
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    listener = free_socket()
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config,
        db=Database(tmp_path / "phone-import.db"),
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
            yield app, mac, listener.getsockname()[1], models


async def _pair(
    mac: httpx.AsyncClient, port: int, *, kind: str = "phone", rights: str = "all"
) -> tuple[Keys, DoorPhone]:
    res = await mac.post("/api/pairing", json={"kind": kind, "rights": rights})
    assert res.status_code == 200, res.text
    keys = Keys.from_code(res.json()["pairing_uri"])
    phone = await DoorPhone.connect(keys, port)
    return keys, phone


def test_phone_agent_name_without_adapter() -> None:
    assert AGENT_NAMES["phone"] == "iPhone"
    assert "phone" not in ADAPTERS


def test_import_phone_declares_all_scope(tmp_path: Path) -> None:
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    app = create_app(config=config, enable_mdns=False, enable_wormhole=False)
    matches = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/sessions/import-phone"
        and "POST" in getattr(route, "methods", set())
    ]
    assert len(matches) == 1
    assert route_scopes(matches[0]) == ["all"]


async def test_import_phone_access_controls(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (app, mac, port, _):
        # Mac loopback is rejected even with valid bearer auth and valid or invalid bodies.
        mac_valid = await mac.post("/api/sessions/import-phone", json=_sample_payload())
        assert mac_valid.status_code == 403
        assert mac_valid.json() == {"detail": words.PHONE_IMPORT_ONLY}

        mac_extra = await mac.post(
            "/api/sessions/import-phone", json={"api_key": "sk-test", "sessions": []}
        )
        assert mac_extra.status_code == 403

        # Unauthenticated loopback fails with 401.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
        ) as anon:
            assert (
                await anon.post("/api/sessions/import-phone", json=_sample_payload())
            ).status_code == 401

        _, look = await _pair(mac, port, kind="phone", rights="look")
        _, answer = await _pair(mac, port, kind="phone", rights="answer")
        _, paired_mac = await _pair(mac, port, kind="mac", rights="all")
        try:
            assert (
                await look.request("POST", "/api/sessions/import-phone", json=_sample_payload())
            ).status == 403
            assert (
                await answer.request("POST", "/api/sessions/import-phone", json=_sample_payload())
            ).status == 403
            assert (
                await paired_mac.request("POST", "/api/sessions/import-phone", json=_sample_payload())
            ).status == 403
        finally:
            await look.leave()
            await answer.leave()
            await paired_mac.leave()


async def test_import_phone_rejects_extra_fields_and_bad_values(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (_, mac, port, _):
        _, phone = await _pair(mac, port)
        try:
            secret_key = "sk-proj1234567890abcdef"
            top_extra = _sample_payload()
            top_extra["api_key"] = secret_key
            res = await phone.request("POST", "/api/sessions/import-phone", json=top_extra)
            assert res.status == 422
            assert secret_key not in res.body.decode()

            session_extra = _sample_payload(api_key=secret_key)
            res = await phone.request("POST", "/api/sessions/import-phone", json=session_extra)
            assert res.status == 422
            assert secret_key not in res.body.decode()

            msg_extra = _sample_payload()
            msg_extra["sessions"][0]["messages"][0]["api_key"] = secret_key
            res = await phone.request("POST", "/api/sessions/import-phone", json=msg_extra)
            assert res.status == 422
            assert secret_key not in res.body.decode()

            bad_model = _sample_payload(model_id="   ")
            assert (
                await phone.request("POST", "/api/sessions/import-phone", json=bad_model)
            ).status == 422

            long_model = _sample_payload(model_id="m" * 129)
            assert (
                await phone.request("POST", "/api/sessions/import-phone", json=long_model)
            ).status == 422

            bad_role = _sample_payload()
            bad_role["sessions"][0]["messages"][0]["role"] = "tool"
            assert (
                await phone.request("POST", "/api/sessions/import-phone", json=bad_role)
            ).status == 422

            naive_time = _sample_payload(created_at="2026-12-26T08:02:11")
            assert (
                await phone.request("POST", "/api/sessions/import-phone", json=naive_time)
            ).status == 422

            bad_secret_time = "sk-testSecretValue123456"
            for bad_payload in (
                _sample_payload(created_at=bad_secret_time),
                _sample_payload(updated_at=bad_secret_time),
                _sample_payload(
                    messages=[
                        {
                            "client_message_id": "m-1",
                            "role": "user",
                            "content": "hi",
                            "created_at": bad_secret_time,
                        }
                    ]
                ),
            ):
                res = await phone.request("POST", "/api/sessions/import-phone", json=bad_payload)
                assert res.status == 422
                assert bad_secret_time not in res.body.decode()
        finally:
            await phone.leave()


async def test_import_phone_creates_scrubs_and_deduplicates(tmp_path: Path) -> None:
    secret_key = "sk-projSecretValue1234567890"
    secret_email = "owner@example.com"
    secret_plain = "mysecretvalue123"
    secret_pass = "mysecretpass1"
    secret_key_line = "shortline123"
    secret_label = "ghp_secretLabelToken1234567890"
    private_key = (
        "-----BEGIN OPENSSH PRIVATE KEY-----\n"
        f"{secret_key_line}\n"
        "-----END OPENSSH PRIVATE KEY-----"
    )

    async with _helper(tmp_path) as (app, mac, port, _):
        _, phone = await _pair(mac, port)
        try:
            empty_res = await phone.request(
                "POST", "/api/sessions/import-phone", json={"sessions": []}
            )
            assert empty_res.status == 200
            assert empty_res.json() == {"imported": []}

            payload = {
                "sessions": [
                    {
                        "client_session_id": "cs-1",
                        "title": (
                            f"Key {secret_key} for {secret_email} "
                            f"https://example.com/hook?api_key={secret_plain}"
                        ),
                        "model_id": "apple-foundation",
                        "model_label": f"Custom {secret_label} API_KEY: {secret_plain}",
                        "created_at": "2026-12-26T08:02:11Z",
                        "updated_at": "2026-12-26T08:04:00Z",
                        "messages": [
                            {
                                "client_message_id": "m-1",
                                "role": "user",
                                "content": (
                                    f"Check {secret_key}, {secret_email}, "
                                    f"https://user:{secret_pass}@example.com/repo, "
                                    f"OPENAI_API_KEY={secret_plain}"
                                ),
                                "created_at": "2026-12-26T08:02:11Z",
                            },
                            {
                                "client_message_id": "m-2",
                                "role": "assistant",
                                "content": (
                                    f"Remove OPENAI_API_KEY = {secret_plain}\n"
                                    f"API_KEY: {secret_plain}\n"
                                    f"{private_key}"
                                ),
                                "created_at": "2026-12-26T08:03:00Z",
                            },
                            {
                                # Duplicate ID inside the same request is ignored.
                                "client_message_id": "m-2",
                                "role": "assistant",
                                "content": "duplicate ignored",
                                "created_at": "2026-12-26T08:03:30Z",
                            },
                        ],
                    }
                ]
            }
            created = await phone.request("POST", "/api/sessions/import-phone", json=payload)
            assert created.status == 200, created.body
            row = created.json()["imported"][0]
            assert row["client_session_id"] == "cs-1"
            assert row["status"] == "created"
            assert row["messages_added"] == 2
            session_id = row["session_id"]
            assert session_id and session_id.startswith("s-phone-")

            phone_dir = get_config_path().parent / "phone-sessions"
            assert phone_dir.is_dir()
            assert list(phone_dir.iterdir()) == []

            detail = (await mac.get(f"/api/sessions/{session_id}")).json()
            summary = detail["session"]
            assert summary["agent_id"] == "phone"
            assert summary["model_id"] == "apple-foundation"
            assert summary["workspace_path"] == str(phone_dir.resolve())
            assert summary["work"]["state"] == "done"
            assert summary["work"]["why"] == "answered"
            assert summary["origin_label"] == "Custom ... API_KEY: ..."
            assert secret_key not in summary["title"]
            assert secret_email not in summary["title"]
            assert secret_plain not in summary["title"]
            assert secret_label not in summary["origin_label"]
            assert secret_plain not in summary["origin_label"]

            listed = (await mac.get("/api/sessions")).json()["sessions"]
            match = next(s for s in listed if s["id"] == session_id)
            assert match["origin_label"] == "Custom ... API_KEY: ..."

            messages = detail["messages"]
            assert [m["role"] for m in messages] == ["user", "assistant"]
            for secret in (
                secret_key,
                secret_email,
                secret_plain,
                secret_pass,
                secret_key_line,
                "BEGIN OPENSSH PRIVATE KEY",
                secret_label,
            ):
                assert secret not in messages[0]["content"]
                assert secret not in messages[1]["content"]

            # Raw SQLite rows and search index hold no secret values.
            with sqlite3.connect(app.state.db.db_path) as conn:
                session_dump = repr(
                    conn.execute("SELECT title FROM sessions WHERE id = ?", (session_id,)).fetchall()
                )
                label_dump = repr(
                    conn.execute(
                        "SELECT model_label FROM imported_phone_sessions WHERE session_id = ?",
                        (session_id,),
                    ).fetchall()
                )
                msg_dump = repr(
                    conn.execute(
                        "SELECT content FROM messages WHERE session_id = ?", (session_id,)
                    ).fetchall()
                )
                fts_dump = repr(
                    conn.execute(
                        "SELECT title, meta, body FROM search_index WHERE session_id = ?",
                        (session_id,),
                    ).fetchall()
                )
            for dump in (session_dump, label_dump, msg_dump, fts_dump):
                for secret in (
                    secret_key,
                    secret_email,
                    secret_plain,
                    secret_pass,
                    secret_key_line,
                    "BEGIN OPENSSH PRIVATE KEY",
                    secret_label,
                ):
                    assert secret not in dump

            # Re-sending identical payload returns existing with zero new messages.
            again = await phone.request("POST", "/api/sessions/import-phone", json=payload)
            assert again.status == 200
            assert again.json() == {
                "imported": [
                    {
                        "client_session_id": "cs-1",
                        "session_id": session_id,
                        "status": "existing",
                        "messages_added": 0,
                    }
                ]
            }

            # Sending a follow-up appends only the unseen message, broadcasts it, and returns updated.
            recorder = _Recorder()
            app.state.agent.broadcaster.connect(session_id, recorder)  # type: ignore[arg-type]
            payload["sessions"][0]["updated_at"] = "2026-12-26T08:10:00Z"
            payload["sessions"][0]["messages"].append(
                {
                    "client_message_id": "m-3",
                    "role": "user",
                    "content": "And retry backoff?",
                    "created_at": "2026-12-26T08:10:00Z",
                }
            )
            updated = await phone.request("POST", "/api/sessions/import-phone", json=payload)
            assert updated.status == 200
            assert updated.json() == {
                "imported": [
                    {
                        "client_session_id": "cs-1",
                        "session_id": session_id,
                        "status": "updated",
                        "messages_added": 1,
                    }
                ]
            }
            await _wait_for_events(recorder, 1)
            assert recorder.events[0]["type"] == "message_created"
            assert recorder.events[0]["message"]["content"] == "And retry backoff?"
            after_detail = (await mac.get(f"/api/sessions/{session_id}")).json()
            assert len(after_detail["messages"]) == 3
            assert after_detail["messages"][2]["content"] == "And retry backoff?"
            assert after_detail["session"]["updated_at"] == "2026-12-26T08:10:00Z"
        finally:
            await phone.leave()


async def test_import_phone_strips_control_and_bidi_chars(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (_, mac, port, _):
        _, phone = await _pair(mac, port)
        try:
            payload = _sample_payload(
                client_session_id="ctrl-1",
                title="Invoice\u202egnp.pdf\x1b[31m",
                model_label="Model\x00\u202e",
            )
            res = await phone.request("POST", "/api/sessions/import-phone", json=payload)
            assert res.status == 200
            sid = res.json()["imported"][0]["session_id"]
            summary = (await mac.get(f"/api/sessions/{sid}")).json()["session"]
            assert "\u202e" not in summary["title"]
            assert "\x1b" not in summary["title"]
            assert summary["title"] == "Invoice gnp.pdf"
            assert summary["origin_label"] == "Model"
        finally:
            await phone.leave()


async def test_import_phone_same_message_id_across_sessions(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (_, mac, port, _):
        _, phone = await _pair(mac, port)
        try:
            first = await phone.request(
                "POST",
                "/api/sessions/import-phone",
                json=_sample_payload(
                    client_session_id="cs-1",
                    messages=[
                        {"client_message_id": "m-1", "role": "user", "content": "First question"}
                    ],
                ),
            )
            second = await phone.request(
                "POST",
                "/api/sessions/import-phone",
                json=_sample_payload(
                    client_session_id="cs-2",
                    messages=[
                        {"client_message_id": "m-1", "role": "user", "content": "Second question"}
                    ],
                ),
            )
            assert first.status == 200 and second.status == 200
            row1 = first.json()["imported"][0]
            row2 = second.json()["imported"][0]
            assert (row1["status"], row1["messages_added"]) == ("created", 1)
            assert (row2["status"], row2["messages_added"]) == ("created", 1)

            msgs1 = (await mac.get(f"/api/sessions/{row1['session_id']}")).json()["messages"]
            msgs2 = (await mac.get(f"/api/sessions/{row2['session_id']}")).json()["messages"]
            assert [m["content"] for m in msgs1] == ["First question"]
            assert [m["content"] for m in msgs2] == ["Second question"]

            assert (await mac.delete(f"/api/sessions/{row1['session_id']}")).status_code == 200
            retry_second = await phone.request(
                "POST",
                "/api/sessions/import-phone",
                json=_sample_payload(
                    client_session_id="cs-2",
                    messages=[
                        {"client_message_id": "m-1", "role": "user", "content": "Second question"}
                    ],
                ),
            )
            assert retry_second.status == 200
            assert retry_second.json()["imported"][0] == {
                "client_session_id": "cs-2",
                "session_id": row2["session_id"],
                "status": "existing",
                "messages_added": 0,
            }
            msgs2_after = (await mac.get(f"/api/sessions/{row2['session_id']}")).json()["messages"]
            assert [m["content"] for m in msgs2_after] == ["Second question"]
        finally:
            await phone.leave()


async def test_import_phone_optional_fields_and_phone_isolation(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (_, mac, port, _):
        _, phone_a = await _pair(mac, port)
        _, phone_b = await _pair(mac, port)
        try:
            minimal = {
                "sessions": [
                    {
                        "client_session_id": "shared-id",
                        "model_id": "apple-foundation",
                        "messages": [
                            {
                                "client_message_id": "shared-msg",
                                "role": "user",
                                "content": "Hello",
                            }
                        ],
                    }
                ]
            }
            res_a = await phone_a.request("POST", "/api/sessions/import-phone", json=minimal)
            res_b = await phone_b.request("POST", "/api/sessions/import-phone", json=minimal)
            assert res_a.status == 200 and res_b.status == 200
            id_a = res_a.json()["imported"][0]["session_id"]
            id_b = res_b.json()["imported"][0]["session_id"]
            assert id_a != id_b
            detail_a = (await mac.get(f"/api/sessions/{id_a}")).json()["session"]
            assert detail_a["title"] == "New session"
            assert detail_a["origin_label"] is None
            assert detail_a["agent_id"] == "phone"
        finally:
            await phone_a.leave()
            await phone_b.leave()


async def test_import_phone_tombstone_and_undo_delete(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / ".env").write_text("DB_PASSWORD=winter2026\n", encoding="utf-8")

    async with _helper(tmp_path) as (app, mac, port, _):
        keys, phone = await _pair(mac, port)
        try:
            # Hard delete creates a permanent tombstone.
            first = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="del-1")
            )
            sid = first.json()["imported"][0]["session_id"]
            assert (await mac.delete(f"/api/sessions/{sid}")).status_code == 200

            with sqlite3.connect(app.state.db.db_path) as conn:
                tomb = conn.execute(
                    "SELECT session_id, deleted_at FROM imported_phone_sessions "
                    "WHERE phone_id = ? AND client_session_id = ?",
                    (keys.id, "del-1"),
                ).fetchone()
            assert tomb is not None
            assert tomb[0] is None
            assert tomb[1] is not None

            resend = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="del-1")
            )
            assert resend.status == 200
            assert resend.json() == {
                "imported": [
                    {
                        "client_session_id": "del-1",
                        "session_id": None,
                        "status": "deleted",
                        "messages_added": 0,
                    }
                ]
            }
            assert (await mac.get(f"/api/sessions/{sid}")).status_code == 404

            # Soft delete blocks re-import without destroying undo-delete.
            second = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="del-2")
            )
            sid2 = second.json()["imported"][0]["session_id"]
            assert (await mac.delete(f"/api/sessions/{sid2}?undo=true")).status_code == 200

            during_undo = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="del-2")
            )
            assert during_undo.status == 200
            assert during_undo.json()["imported"][0]["status"] == "deleted"

            assert (await mac.post(f"/api/sessions/{sid2}/undo-delete")).status_code == 200
            restored = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="del-2")
            )
            assert restored.status == 200
            assert restored.json()["imported"][0] == {
                "client_session_id": "del-2",
                "session_id": sid2,
                "status": "existing",
                "messages_added": 0,
            }

            # Switching away from "phone" keeps already-imported messages as existing,
            # refuses unseen follow-ups with "conflict", and still tombstones on delete.
            assert (
                await mac.patch(
                    f"/api/sessions/{sid2}",
                    json={"agent_id": "local", "workspace_path": str(repo_dir)},
                )
            ).status_code == 200

            switched_same = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="del-2")
            )
            assert switched_same.status == 200
            assert switched_same.json()["imported"][0] == {
                "client_session_id": "del-2",
                "session_id": sid2,
                "status": "existing",
                "messages_added": 0,
            }

            follow_up = _sample_payload(client_session_id="del-2")
            follow_up["sessions"][0]["messages"].append(
                {
                    "client_message_id": "m-3",
                    "role": "assistant",
                    "content": "Use winter2026",
                    "created_at": "2026-12-26T08:09:00Z",
                }
            )
            switched_new = await phone.request(
                "POST", "/api/sessions/import-phone", json=follow_up
            )
            assert switched_new.status == 200
            assert switched_new.json()["imported"][0] == {
                "client_session_id": "del-2",
                "session_id": sid2,
                "status": "conflict",
                "messages_added": 0,
            }
            assert len(await app.state.db.list_messages(sid2)) == 2
            with sqlite3.connect(app.state.db.db_path) as conn:
                assert "winter2026" not in repr(
                    conn.execute(
                        "SELECT content FROM messages WHERE session_id = ?", (sid2,)
                    ).fetchall()
                )
                assert "winter2026" not in repr(
                    conn.execute(
                        "SELECT body FROM search_index WHERE session_id = ?", (sid2,)
                    ).fetchall()
                )

            assert (await mac.delete(f"/api/sessions/{sid2}")).status_code == 200
            after_switch_del = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="del-2")
            )
            assert after_switch_del.json()["imported"][0]["status"] == "deleted"
        finally:
            await phone.leave()


async def test_import_phone_env_scrub_when_workspace_changes(tmp_path: Path) -> None:
    repo_dir = tmp_path / "env-repo"
    repo_dir.mkdir()
    (repo_dir / ".env").write_text("DB_PASSWORD=winter2026\n", encoding="utf-8")

    async with _helper(tmp_path) as (app, mac, port, _):
        _, phone = await _pair(mac, port)
        try:
            created = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="env-1")
            )
            sid = created.json()["imported"][0]["session_id"]
            assert (
                await mac.patch(f"/api/sessions/{sid}", json={"workspace_path": str(repo_dir)})
            ).status_code == 200

            recorder = _Recorder()
            app.state.agent.broadcaster.connect(sid, recorder)  # type: ignore[arg-type]
            payload = _sample_payload(client_session_id="env-1")
            payload["sessions"][0]["messages"].append(
                {
                    "client_message_id": "m-3",
                    "role": "user",
                    "content": "Use winter2026",
                    "created_at": "2026-12-26T08:11:00Z",
                }
            )
            res = await phone.request("POST", "/api/sessions/import-phone", json=payload)
            assert res.status == 200
            assert res.json()["imported"][0]["status"] == "updated"
            assert res.json()["imported"][0]["messages_added"] == 1

            await _wait_for_events(recorder, 1)
            assert "winter2026" not in repr(recorder.events)
            with sqlite3.connect(app.state.db.db_path) as conn:
                assert "winter2026" not in repr(
                    conn.execute(
                        "SELECT content FROM messages WHERE session_id = ?", (sid,)
                    ).fetchall()
                )
                assert "winter2026" not in repr(
                    conn.execute(
                        "SELECT body FROM search_index WHERE session_id = ?", (sid,)
                    ).fetchall()
                )
        finally:
            await phone.leave()


async def test_handle_user_message_refuses_phone_session(tmp_path: Path) -> None:
    async with _helper(tmp_path) as (app, mac, port, models):
        _, phone = await _pair(mac, port)
        try:
            created = await phone.request(
                "POST", "/api/sessions/import-phone", json=_sample_payload(client_session_id="ro-1")
            )
            sid = created.json()["imported"][0]["session_id"]

            recorder = _Recorder()
            app.state.agent.broadcaster.connect(sid, recorder)  # type: ignore[arg-type]
            await app.state.agent.handle_user_message(sid, "Continue this on Mac")
            await _wait_for_events(recorder, 1)

            assert not app.state.agent.is_running(sid)
            assert recorder.events == [
                {"type": "error", "message": words.PHONE_SESSION_READ_ONLY}
            ]
            session = await app.state.db.get_session(sid)
            assert session is not None
            assert session.last_run is None
            assert session.model_id == "apple-foundation"
            assert len(await app.state.db.list_messages(sid)) == 2
            assert session.origin_label == "Apple’s model on iPhone"

            # handle_steer and handle_load_model refuse phone sessions without loading or mutating model_id.
            recorder.events.clear()
            await app.state.agent.handle_steer(sid, "Steer on Mac")
            await _wait_for_events(recorder, 1)
            assert recorder.events == [
                {"type": "error", "message": words.PHONE_SESSION_READ_ONLY}
            ]

            recorder.events.clear()
            await app.state.agent.handle_load_model(sid, "qwen3-14b")
            await _wait_for_events(recorder, 1)
            assert recorder.events == [
                {"type": "error", "message": words.PHONE_SESSION_READ_ONLY}
            ]
            assert models.load_calls == []
            session = await app.state.db.get_session(sid)
            assert session is not None and session.model_id == "apple-foundation"

            # dispatch_ws_client_event routes all three events to the same refusal.
            for ws_payload in (
                {"type": "send_message", "content": "hi"},
                {"type": "steer", "content": "hi"},
                {"type": "load_model", "model_id": "qwen3-14b"},
            ):
                recorder.events.clear()
                await dispatch_ws_client_event(
                    session_id=sid,
                    payload=ws_payload,
                    agent=app.state.agent,
                    send_json=recorder.send_json,
                    rights="all",
                )
                await _wait_for_events(recorder, 1)
                assert recorder.events == [
                    {"type": "error", "message": words.PHONE_SESSION_READ_ONLY}
                ], ws_payload
            assert models.load_calls == []
            session = await app.state.db.get_session(sid)
            assert session is not None
            assert session.model_id == "apple-foundation"
            assert session.last_run is None
            assert len(await app.state.db.list_messages(sid)) == 2
        finally:
            await phone.leave()
