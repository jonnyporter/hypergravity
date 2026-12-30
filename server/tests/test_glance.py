"""Tests for glance snapshots, agent widgets, message POST, MCP update_widget, and push packing."""

from __future__ import annotations

import asyncio
import json
import math
import subprocess
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from hypergravity_server import glance as glance_mod
from hypergravity_server import notifications as notif_mod
from hypergravity_server import words
from hypergravity_server.agents.external_mcp import EXTERNAL_MCP_TOOLS, mcp_token_path
from hypergravity_server.config import ServerConfig, decode_key, get_db_path, load_or_create_config
from hypergravity_server.db import Database, utc_now
from hypergravity_server.files import env
from hypergravity_server.git_run import GitProblem
from hypergravity_server.glance import safe_caller_by, save_widget
from hypergravity_server.glance_api import register_glance_routes
from hypergravity_server.hyg.mcp import SKILL_TEXT
from hypergravity_server.main import create_app
from hypergravity_server.models import ApprovalRequest
from hypergravity_server.notifications import PushRegistrationRequest, _pack_glance_fields
from hypergravity_server.rights import route_scopes, verify_route_scopes
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket
from tests.test_external_mcp import _call_tool, _raw_mcp, _sse_json
from tests.test_notifications import (
    APNS_TOKEN,
    FakePushServer,
    _decrypt_box,
    _make_harness,
    _until,
    _wrapped_apns_size,
)
from tests.test_server import MockLMStudioClient


def _init_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=folder, check=True)
    subprocess.run(["git", "config", "user.email", "test@localhost"], cwd=folder, check=True)
    (folder / "hello.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=folder, check=True)
    subprocess.run(["git", "commit", "-qm", "First"], cwd=folder, check=True)
    return folder.resolve()


def _approval(command: str, *, sid: str, aid: str, sandboxed: bool = True) -> ApprovalRequest:
    return ApprovalRequest(
        id=aid,
        session_id=sid,
        tool_call_id=f"tool-{aid}",
        tool_name="run_command",
        summary="",
        arguments_json=json.dumps({"command": command}),
        command=command,
        sandboxed=sandboxed,
        created_at=utc_now(),
    )


def _pair_phone_code(app: Any, rights: str) -> Keys:
    secret = app.state.devices.invite(kind="phone", rights=rights)
    pub = app.state.devices.public_key
    return Keys(decode_key(pub), decode_key(secret))


async def test_glance_routes_scopes_and_no_store(tmp_path: Path) -> None:
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    listener = free_socket()
    port = listener.getsockname()[1]
    app = create_app(
        config=config,
        db=Database(get_db_path()),
        lmstudio=MockLMStudioClient(),
        network=listener,
        enable_mdns=False,
        enable_wormhole=False,
    )
    # Verify all five glance routes pass fail-closed scope checking without failing on unrelated routes.
    scoped_app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    async def _noop_auth() -> None:
        return None

    register_glance_routes(scoped_app, _noop_auth)
    verify_route_scopes(scoped_app)
    expected_scopes = {
        ("GET", "/api/glance"): ["look"],
        ("GET", "/api/widgets"): ["look"],
        ("PUT", "/api/widgets/{slot}"): ["all"],
        ("DELETE", "/api/widgets/{slot}"): ["all"],
        ("POST", "/api/sessions/{session_id}/messages"): ["all"],
    }
    found: dict[tuple[str, str], list[str]] = {}
    for route in app.routes:
        path = getattr(route, "path", "")
        for method in getattr(route, "methods", ()):
            if (method, path) in expected_scopes:
                found[(method, path)] = route_scopes(route)
    assert found == expected_scopes

    headers = {"Authorization": f"Bearer {config.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as mac,
    ):
        for method, path in (
            ("GET", "/api/glance"),
            ("GET", "/api/widgets"),
            ("DELETE", "/api/widgets/missing"),
        ):
            resp = await mac.request(method, path)
            assert resp.headers["cache-control"] == "no-store"
        assert (await mac.put("/api/widgets/missing")).headers["cache-control"] == "no-store"
        assert (
            await mac.post("/api/sessions/missing/messages", json={"content": "hi"})
        ).headers["cache-control"] == "no-store"

        look_phone = await DoorPhone.connect(_pair_phone_code(app, "look"), port)
        answer_phone = await DoorPhone.connect(_pair_phone_code(app, "answer"), port)
        try:
            for phone in (look_phone, answer_phone):
                assert (await phone.request("GET", "/api/glance")).status == 200
                assert (await phone.request("GET", "/api/widgets")).status == 200
                assert (
                    await phone.request(
                        "PUT",
                        "/api/widgets/slot-1",
                        json={"form": "metric", "title": "Tests", "value": "12"},
                    )
                ).status == 403
                assert (await phone.request("DELETE", "/api/widgets/slot-1")).status == 403
                assert (
                    await phone.request(
                        "POST", "/api/sessions/missing/messages", json={"content": "hi"}
                    )
                ).status == 403
        finally:
            await look_phone.leave()
            await answer_phone.leave()


async def test_glance_filters_later_archived_and_scrubs_top(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "harbor-api")
    secret = "glanceSecretToken987654"
    (repo / ".env").write_text(f"API_SECRET={secret}\n", encoding="utf-8")

    config = ServerConfig(token="test-token-value-12345", default_workspace=str(repo))
    app = create_app(
        config=config,
        db=Database(get_db_path()),
        lmstudio=MockLMStudioClient(),
        enable_mdns=False,
        enable_wormhole=False,
    )
    headers = {"Authorization": f"Bearer {config.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as mac,
    ):
        db: Database = app.state.db
        agent = app.state.agent
        work = app.state.work

        empty_resp = await mac.get("/api/glance")
        assert empty_resp.status_code == 200
        assert empty_resp.headers["cache-control"] == "no-store"
        empty = empty_resp.json()
        assert empty["counts"] == {"needs_you": 0, "working": 0, "ready": 0}
        assert empty["top"] is None
        assert empty["limits"] == []
        assert empty["widgets"] == []
        assert isinstance(empty["updated_at"], int)

        # Active approval session (visible, should be top).
        s_top = await db.create_session(title=f"Fix {secret} clash", workspace_path=str(repo), model_id="m")
        await work.created(s_top)
        await db.update_session(s_top.id, pinned=True)
        a_top = _approval("npm test", sid=s_top.id, aid="a1", sandboxed=True)
        f_top = await agent.wait_for_approval(a_top, "r1")
        await db.create_approval(a_top)
        await agent.broadcaster.broadcast(s_top.id, {"type": "approval_required", "approval": a_top.model_dump()})
        await _until(lambda: work.work_for(agent.with_status(s_top)).why == "approval")

        # Snoozed with future ISO timestamp (excluded).
        s_later = await db.create_session(title="Snoozed ISO", workspace_path=str(repo), model_id="m")
        await work.created(s_later)
        await db.begin_run(s_later.id, "2026-12-25T10:00:00Z")
        await db.end_run(s_later.id, "completed")
        work.is_news(s_later.id)
        await db.update_session(s_later.id, later_until="2099-01-01T00:00:00Z")

        # Snoozed with "needs_you" sentinel (excluded).
        s_later_ny = await db.create_session(title="Snoozed sentinel", workspace_path=str(repo), model_id="m")
        await work.created(s_later_ny)
        await db.begin_run(s_later_ny.id, "2026-12-25T10:00:00Z")
        await db.end_run(s_later_ny.id, "completed")
        work.is_news(s_later_ny.id)
        await db.update_session(s_later_ny.id, later_until="needs_you")

        # Expired later_until (included as ready).
        s_expired = await db.create_session(title="Expired snooze", workspace_path=str(repo), model_id="m")
        await work.created(s_expired)
        await db.begin_run(s_expired.id, "2026-12-25T10:00:00Z")
        await db.end_run(s_expired.id, "completed")
        work.is_news(s_expired.id)
        await db.update_session(s_expired.id, later_until="2020-01-01T00:00:00Z")

        # Archived session (excluded).
        s_arch = await db.create_session(title="Archived", workspace_path=str(repo), model_id="m")
        await work.created(s_arch)
        await db.begin_run(s_arch.id, "2026-12-25T10:00:00Z")
        await db.end_run(s_arch.id, "completed")
        work.is_news(s_arch.id)
        await db.update_session(s_arch.id, archived_at=utc_now())

        # Seed pacing readings on catalog agents.
        now = time.time()
        pacer = agent.agents.pacer
        pacer.saw("claude", [{"name": "5 hours", "used": 0.999, "resets_at": now + 120},
                             {"name": "Week", "used": 0.92, "resets_at": now + 6 * 86400}], now - 10)
        pacer.saw("codex", [{"name": "Week", "used": 0.20, "resets_at": now + 3 * 86400}], now - 5)

        resp = await mac.get("/api/glance")
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store"
        body = resp.json()
        assert body["counts"] == {"needs_you": 1, "working": 0, "ready": 1}
        top = body["top"]
        assert top is not None
        assert top["session_id"] == s_top.id
        assert secret not in top["title"]
        assert top["project"] == "harbor-api"
        assert top["state"] == "needs_you"
        assert top["why"] == "approval"
        assert top["pinned"] is True
        assert top["at_stake"] is False
        assert top["fits_banner"] is True
        assert isinstance(top["started_at"], int)
        assert len(top["title"]) <= 48
        assert len(top["line"]) <= 60

        limits = body["limits"]
        assert [row["agent_id"] for row in limits] == ["claude", "codex"]
        assert limits[0]["left"] == pytest.approx(0.08, abs=0.001)
        assert limits[0]["pace"] == "saving"
        assert limits[1]["left"] == pytest.approx(0.80, abs=0.001)
        assert limits[1]["pace"] == "plenty"
        assert isinstance(limits[0]["resets_at"], int)
        expired = glance_mod.collect_limits(agent.agents, now=now + 8 * 86400)
        assert {row["agent_id"]: row["resets_at"] for row in expired} == {
            "claude": int(now + 6 * 86400), "codex": int(now + 3 * 86400),
        }
        assert isinstance(limits[0]["seen_at"], int)

        f_top.cancel()
        monkeypatch.undo()


async def test_widgets_validation_caps_reserved_by_rate_limit_and_slots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1_798_233_240.0]
    monkeypatch.setattr(glance_mod.time, "time", lambda: now[0])

    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    listener = free_socket()
    port = listener.getsockname()[1]
    app = create_app(
        config=config,
        db=Database(get_db_path()),
        lmstudio=MockLMStudioClient(),
        network=listener,
        enable_mdns=False,
        enable_wormhole=False,
    )
    headers = {"Authorization": f"Bearer {config.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as mac,
    ):
        # All 4 valid forms plus truncation caps.
        r1 = await mac.put(
            "/api/widgets/m-1",
            json={
                "form": "metric",
                "title": "A" * 55,
                "value": "V" * 24,
                "note": "N" * 80,
                "by": "B" * 45,
            },
        )
        assert r1.status_code == 200
        assert r1.headers["cache-control"] == "no-store"
        w1 = r1.json()
        assert w1["slot"] == "m-1"
        assert w1["form"] == "metric"
        assert len(w1["title"]) == 40
        assert len(w1["value"]) == 16
        assert len(w1["note"]) == 60
        assert len(w1["by"]) == 32
        assert w1["expires_at"] == w1["updated_at"] + 21600

        r2 = await mac.put(
            "/api/widgets/p_1",
            json={
                "form": "progress",
                "title": "Route migration",
                "value": "P" * 28,
                "progress": 0.67,
                "note": "6 remaining",
                "expires_in_seconds": 3600,
            },
        )
        assert r2.status_code == 200
        w2 = r2.json()
        assert w2["by"] == "hyg"
        assert len(w2["value"]) == 20
        assert w2["progress"] == 0.67
        assert w2["expires_at"] == w2["updated_at"] + 3600

        r3 = await mac.put(
            "/api/widgets/list1",
            json={
                "form": "list",
                "title": "Checks",
                "items": [{"label": "L" * 40, "value": "X" * 20}],
            },
        )
        assert r3.status_code == 200
        w3 = r3.json()
        assert len(w3["items"][0]["label"]) == 32
        assert len(w3["items"][0]["value"]) == 16

        r4 = await mac.put(
            "/api/widgets/stat1",
            json={"form": "status", "title": "Nightly", "status": "ready", "note": "2 drafts"},
        )
        assert r4.status_code == 200
        assert r4.json()["status"] == "ready"

        # Reserved `by` values rejected case-insensitively, across invisible chars, and NFKC confusables.
        for bad_by in (
            "hypergravity",
            "SYSTEM",
            "Verified",
            "mac",
            "hyper\u202egravity",
            "\uff4d\uff41\uff43",
            "\uff53\uff59\uff53\uff54\uff45\uff4d",
            "\uff48ypergravity",
        ):
            bad = await mac.put(
                "/api/widgets/badby",
                json={"form": "metric", "title": "T", "value": "1", "by": bad_by},
            )
            assert bad.status_code == 422, bad_by
            assert bad.json()["detail"] == words.WIDGET_BAD_BY
        assert safe_caller_by("\uff4d\uff41\uff43", fallback="Phone") == "Phone"

        # Huge integer progress returns 422 instead of overflowing float().
        huge_raw = '{"form":"progress","title":"T","value":"1","progress":' + ("9" * 400) + "}"
        huge_resp = await mac.put(
            "/api/widgets/p-huge",
            content=huge_raw,
            headers={"Content-Type": "application/json"},
        )
        assert huge_resp.status_code == 422
        assert huge_resp.json()["detail"] == words.WIDGET_BAD_FORM

        # Bad slot IDs, bad forms, wrong fields, 5 items, > 16 KB.
        for bad_slot in ("Bad", "a" * 33, "-lead", "has space"):
            res = await mac.put(
                f"/api/widgets/{bad_slot}",
                json={"form": "metric", "title": "T", "value": "1"},
            )
            assert res.status_code == 422, bad_slot

        bad_payloads: list[dict[str, Any]] = [
            {"form": "html", "title": "T", "value": "1"},
            {"form": "metric", "title": "T", "value": "1", "extra": "nope"},
            {"form": "metric", "title": "T", "value": "1", "status": "ready"},
            {"form": "progress", "title": "T", "value": "1", "progress": 1.2},
            {"form": "progress", "title": "T", "value": "1", "progress": True},
            {"form": "status", "title": "T", "status": "unknown"},
            {"form": "list", "title": "T", "items": [{"label": "a", "value": "1"}] * 5},
            {"form": "list", "title": "T", "items": [{"label": "a", "value": "1", "extra": "x"}]},
            {"form": "metric", "title": "T", "value": "1", "expires_in_seconds": 0},
            {"form": "metric", "title": "T", "value": "1", "expires_in_seconds": True},
            {"form": "metric", "title": "T", "value": "1", "note": "x" * 17000},
        ]
        for payload in bad_payloads:
            res = await mac.put("/api/widgets/badform", json=payload)
            assert res.status_code == 422, payload.keys()
            assert res.json()["detail"] == words.WIDGET_BAD_FORM

        # Direct save_widget rejects NaN progress and oversized payloads.
        with pytest.raises(glance_mod.WidgetError) as exc:
            await save_widget(
                app.state.db,
                app.state.glance_scrubber,
                "nan-slot",
                {"form": "progress", "title": "T", "value": "1", "progress": math.nan},
            )
        assert exc.value.status == 422
        with pytest.raises(glance_mod.WidgetError) as exc_big:
            await save_widget(
                app.state.db,
                app.state.glance_scrubber,
                "big-slot",
                {"form": "metric", "title": "T", "value": "1", "note": "x" * 20000},
            )
        assert exc_big.value.status == 422
        assert exc_big.value.detail == words.WIDGET_BAD_FORM

        # Rate limit: 1/15 s per slot.
        now[0] += 14
        too_fast = await mac.put(
            "/api/widgets/stat1",
            json={"form": "status", "title": "Nightly", "status": "done"},
        )
        assert too_fast.status_code == 429
        assert too_fast.json()["detail"] == words.WIDGET_TOO_FAST

        now[0] += 1
        ok_again = await mac.put(
            "/api/widgets/stat1",
            json={"form": "status", "title": "Nightly", "status": "done"},
        )
        assert ok_again.status_code == 200
        assert ok_again.json()["status"] == "done"

        # Phone derives `by` from device name, still rejects reserved `by`, and blocks outside project.
        phone = await DoorPhone.connect(_pair_phone_code(app, "all"), port)
        try:
            phone_reserved = await phone.request(
                "PUT",
                "/api/widgets/slot5",
                json={"form": "status", "title": "From phone", "status": "working", "by": "mac"},
            )
            assert phone_reserved.status == 422
            phone_outside = await phone.request(
                "PUT",
                "/api/widgets/slot5",
                json={"form": "status", "title": "From phone", "status": "working", "project": str(tmp_path)},
            )
            assert phone_outside.status == 403
            phone_ok = await phone.request(
                "PUT",
                "/api/widgets/slot5",
                json={"form": "status", "title": "From phone", "status": "working", "by": "Codex"},
            )
            assert phone_ok.status == 200
            device_name = config.devices[next(iter(config.devices))]["name"]
            assert phone_ok.json()["by"] == device_name
        finally:
            await phone.leave()

        # Fill 6th slot, verify 7th returns 409, delete frees a slot.
        s6 = await mac.put("/api/widgets/slot6", json={"form": "metric", "title": "Six", "value": "6"})
        assert s6.status_code == 200
        s7 = await mac.put("/api/widgets/slot7", json={"form": "metric", "title": "Seven", "value": "7"})
        assert s7.status_code == 409
        assert s7.json()["detail"] == words.WIDGET_TOO_FULL

        ls = await mac.get("/api/widgets")
        assert ls.status_code == 200
        assert ls.headers["cache-control"] == "no-store"
        assert len(ls.json()["widgets"]) == 6

        deleted = await mac.delete("/api/widgets/slot6")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "slot": "slot6"}
        assert (await mac.delete("/api/widgets/slot6")).status_code == 404

        s7_retry = await mac.put("/api/widgets/slot7", json={"form": "metric", "title": "Seven", "value": "7"})
        assert s7_retry.status_code == 200

        # Persistence across reopened Database.
        reopened = Database(get_db_path())
        assert len(await reopened.list_agent_widgets()) == 6


async def test_widgets_scrub_via_files_with_keys_on_change_and_without_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "repo")
    (repo / ".env").write_text("CUSTOM_PASS=widgetpw123456\n", encoding="utf-8")
    nongit = tmp_path / "my-site"
    (nongit / "src").mkdir(parents=True)
    (nongit / ".env").write_text("SITE_SECRET=sitesecret12345\n", encoding="utf-8")

    config = ServerConfig(token="test-token-value-12345", default_workspace=str(repo))
    app = create_app(
        config=config,
        db=Database(get_db_path()),
        lmstudio=MockLMStudioClient(),
        enable_mdns=False,
        enable_wormhole=False,
    )
    headers = {"Authorization": f"Bearer {config.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as mac,
    ):
        sess = (await mac.post("/api/sessions", json={"workspace_path": str(repo)})).json()
        await mac.post("/api/sessions", json={"workspace_path": str(nongit)})
        assert not app.state.agent.nets.knows(sess["id"])

        # Scrubs using project path even without agent.nets initialized.
        r_proj = await mac.put(
            "/api/widgets/w-proj",
            json={
                "form": "metric",
                "title": "Run widgetpw123456",
                "value": "sk_live_abc123",
                "note": "key widgetpw123456 API_KEY=fake-secret-99999",
                "by": "widgetpw123456",
                "project": str(repo),
            },
        )
        assert r_proj.status_code == 200
        dumped = json.dumps(r_proj.json())
        assert "widgetpw123456" not in dumped
        assert "sk_live_abc123" not in dumped
        assert "fake-secret-99999" not in dumped
        assert "(hidden: CUSTOM_PASS)" in r_proj.json()["title"]

        # Scrubs parent non-Git .env when caller passes an existing subdirectory.
        r_nongit_sub = await mac.put(
            "/api/widgets/w-site",
            json={
                "form": "metric",
                "title": "Site sitesecret12345",
                "value": "1",
                "project": str(nongit / "src"),
            },
        )
        assert r_nongit_sub.status_code == 200
        assert "sitesecret12345" not in json.dumps(r_nongit_sub.json())
        assert "(hidden: SITE_SECRET)" in r_nongit_sub.json()["title"]

        # Scrubs using session_id and when omitted (all known session projects).
        r_all = await mac.put(
            "/api/widgets/w-all",
            json={
                "form": "list",
                "title": "Env check",
                "items": [{"label": "widgetpw123456", "value": "ok"}],
            },
        )
        assert r_all.status_code == 200
        assert "widgetpw123456" not in json.dumps(r_all.json())

        # Force refresh through main.py's keys.on_change hook with _is_stale disabled.
        sub = repo / "sub"
        sub.mkdir()
        sub_env = sub / ".env"
        sub_env.write_text("SUB_SECRET=subpw987654321\n", encoding="utf-8")
        assert app.state.keys.on_change is not None
        monkeypatch.setattr(glance_mod, "_is_stale", lambda _entry: False)
        await app.state.keys.on_change(str(sub_env), env.Env([], []), env.Env([], []))

        r_sub = await mac.put(
            "/api/widgets/w-sub",
            json={
                "form": "status",
                "title": "Check subpw987654321",
                "status": "working",
                "session_id": sess["id"],
            },
        )
        assert r_sub.status_code == 200
        assert "subpw987654321" not in json.dumps(r_sub.json())
        assert "(hidden: SUB_SECRET)" in r_sub.json()["title"]

        # Subdirectory on a Git repo still merges agent.nets secrets heard on the session.
        monkeypatch.undo()
        await app.state.agent.nets.begin(sess["id"], str(repo))
        app.state.agent.nets.hear(sess["id"], {"path": ".env", "text": "HEARD_PASS=heardpw445566\n"})
        r_heard = await mac.put(
            "/api/widgets/w-heard",
            json={
                "form": "status",
                "title": "Heard heardpw445566",
                "status": "ready",
                "project": str(sub),
            },
        )
        assert r_heard.status_code == 200
        assert "heardpw445566" not in json.dumps(r_heard.json())
        assert "(hidden: HEARD_PASS)" in r_heard.json()["title"]


async def test_send_message_post_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    app = create_app(
        config=config,
        db=Database(get_db_path()),
        lmstudio=MockLMStudioClient(),
        enable_mdns=False,
        enable_wormhole=False,
    )
    headers = {"Authorization": f"Bearer {config.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as mac,
    ):
        # Missing session -> 404.
        missing = await mac.post("/api/sessions/no-such-id/messages", json={"content": "hello"})
        assert missing.status_code == 404
        assert missing.headers["cache-control"] == "no-store"

        sess = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
        sid = sess["id"]

        # Blank content with no images -> 400.
        blank = await mac.post(f"/api/sessions/{sid}/messages", json={"content": "   "})
        assert blank.status_code == 400
        assert blank.headers["cache-control"] == "no-store"

        # Busy session -> 409.
        monkeypatch.setattr(app.state.agent, "is_running", lambda s: s == sid)
        busy = await mac.post(f"/api/sessions/{sid}/messages", json={"content": "hello"})
        assert busy.status_code == 409
        monkeypatch.undo()

        # Prevent real LLM call in background loop while letting real handle_user_message persist the user message.
        app.state.agent._run_loop = AsyncMock(return_value=None)
        sent = await mac.post(
            f"/api/sessions/{sid}/messages",
            json={"content": "Check why retry fails", "images": []},
        )
        assert sent.status_code == 202
        assert sent.headers["cache-control"] == "no-store"
        data = sent.json()
        assert data["status"] == "started"
        assert isinstance(data["message_id"], str) and data["message_id"]
        msgs = await app.state.db.list_messages(sid)
        assert any(m.id == data["message_id"] and m.content == "Check why retry fails" for m in msgs)

        # Two concurrent POSTs passing pre-checks: only one starts, the other receives 409.
        sess2 = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
        sid2 = sess2["id"]
        arrived = [0]
        both_past = asyncio.Event()
        orig_get = app.state.db.get_session

        async def barrier_get(session_id: str, **kwargs: Any) -> Any:
            res = await orig_get(session_id, **kwargs)
            if session_id == sid2 and arrived[0] < 2:
                arrived[0] += 1
                if arrived[0] == 2:
                    both_past.set()
                else:
                    await asyncio.wait_for(both_past.wait(), timeout=2.0)
            return res

        app.state.db.get_session = barrier_get
        r_a, r_b = await asyncio.gather(
            mac.post(f"/api/sessions/{sid2}/messages", json={"content": "First"}),
            mac.post(f"/api/sessions/{sid2}/messages", json={"content": "Second"}),
        )
        app.state.db.get_session = orig_get
        assert sorted([r_a.status_code, r_b.status_code]) == [202, 409]
        winner = r_a if r_a.status_code == 202 else r_b
        msgs2 = await app.state.db.list_messages(sid2)
        assert len([m for m in msgs2 if m.role == "user"]) == 1
        assert msgs2[0].id == winner.json()["message_id"]

        # Stopping race cleared right after handle_user_message returns still responds 409.
        sess3 = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
        sid3 = sess3["id"]
        rt3 = app.state.agent._rt(sid3)
        orig_handle = app.state.agent.handle_user_message

        async def handle_then_clear_stopping(*args: Any, **kwargs: Any) -> None:
            rt3.stopping_run_id = "stopping-1"
            try:
                await orig_handle(*args, **kwargs)
            finally:
                rt3.stopping_run_id = None

        app.state.agent.handle_user_message = handle_then_clear_stopping
        try:
            stop_resp = await mac.post(f"/api/sessions/{sid3}/messages", json={"content": "Late"})
        finally:
            app.state.agent.handle_user_message = orig_handle
            rt3.stopping_run_id = None
        assert stop_resp.status_code == 409
        assert stop_resp.json()["detail"] == "Session is stopping. Try again in a moment."

        # GitProblem during made_ready returns 409 with its detail instead of 202 with None.
        sess4 = (await mac.post("/api/sessions", json={"workspace_path": str(tmp_path)})).json()
        sid4 = sess4["id"]
        orig_made_ready = app.state.work.lander.made_ready
        app.state.work.lander.made_ready = AsyncMock(side_effect=GitProblem("Copy is busy."))
        try:
            git_resp = await mac.post(f"/api/sessions/{sid4}/messages", json={"content": "Go"})
        finally:
            app.state.work.lander.made_ready = orig_made_ready
        assert git_resp.status_code == 409
        assert git_resp.json()["detail"] == "Copy is busy."


async def test_external_mcp_update_widget_and_tool_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "repo")
    outside = _init_repo(tmp_path / "outside")
    (repo / ".env").write_text("MCP_PASS=mcppw11223344\n", encoding="utf-8")

    now = [1_798_233_500.0]
    monkeypatch.setattr(glance_mod.time, "time", lambda: now[0])

    config = ServerConfig(token="admin-token-for-tests-12345", default_workspace=str(repo))
    app = create_app(config=config, db=Database(get_db_path()), enable_mdns=False, enable_wormhole=False)
    headers = {"Authorization": f"Bearer {config.token}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
            headers=headers,
        ) as client,
    ):
        app.state.work.external_mcp._callers_factory = lambda _port: None
        await client.post("/api/sessions", json={"workspace_path": str(repo)})
        enabled = (await client.patch("/api/agents/mcp", json={"enabled": True})).json()
        port = enabled["port"]
        mcp_token = mcp_token_path().read_text(encoding="utf-8").strip()

        assert EXTERNAL_MCP_TOOLS == (
            "check_clash", "run_checks", "make_checkpoint", "ask_person",
            "bring_in", "update_widget", "wait_events",
        )
        assert enabled["tools"] == list(EXTERNAL_MCP_TOOLS)
        for tool in EXTERNAL_MCP_TOOLS:
            assert f"- `{tool}(" in SKILL_TEXT
        code, raw = await _raw_mcp(
            port, token=mcp_token, payload={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
        assert code == 200
        names = [tool["name"] for tool in _sse_json(raw)["result"]["tools"]]
        assert names == list(EXTERNAL_MCP_TOOLS)

        # Outside path rejected with 403.
        _, is_error, err_out = await _call_tool(
            port,
            mcp_token,
            "update_widget",
            {"slot": "ext-1", "form": "status", "title": "Out", "status": "ready", "path": str(outside)},
        )
        assert is_error is True and err_out == {"status": 403, "detail": words.NO_KNOWN_PROJECT}

        # Reserved `by` rejected with 422.
        _, is_error, err_by = await _call_tool(
            port,
            mcp_token,
            "update_widget",
            {"slot": "ext-1", "form": "status", "title": "Bad", "status": "ready", "by": "system"},
        )
        assert is_error is True and err_by == {"status": 422, "detail": words.WIDGET_BAD_BY}

        # Valid call derives `by == "External agent"` and scrubs `.env`.
        _, is_error, saved = await _call_tool(
            port,
            mcp_token,
            "update_widget",
            {
                "slot": "ext-1",
                "form": "status",
                "title": "Check mcppw11223344",
                "status": "working",
                "by": "Codex",
                "path": str(repo),
            },
        )
        assert is_error is False
        assert saved["by"] == "External agent"
        assert "mcppw11223344" not in json.dumps(saved)
        assert "(hidden: MCP_PASS)" in saved["title"]

        # Immediate second update hits 429 rate limit.
        _, is_error, fast = await _call_tool(
            port,
            mcp_token,
            "update_widget",
            {"slot": "ext-1", "form": "status", "title": "Again", "status": "done"},
        )
        assert is_error is True and fast == {"status": 429, "detail": words.WIDGET_TOO_FAST}

        # Oversized payload (> 16 KB) and huge integer progress return 422.
        _, is_error, big = await _call_tool(
            port,
            mcp_token,
            "update_widget",
            {"slot": "ext-big", "form": "metric", "title": "T", "value": "1", "note": "x" * 20000},
        )
        assert is_error is True and big == {"status": 422, "detail": words.WIDGET_BAD_FORM}

        _, is_error, huge = await _call_tool(
            port,
            mcp_token,
            "update_widget",
            {"slot": "ext-huge", "form": "progress", "title": "T", "value": "1", "progress": int("9" * 400)},
        )
        assert is_error is True and huge == {"status": 422, "detail": words.WIDGET_BAD_FORM}

        # Subdirectory `path` resolves to repo root and scrubs heard session net values.
        sub = repo / "sub"
        sub.mkdir()
        sess = (await client.get("/api/sessions")).json()["sessions"][0]
        await app.state.agent.nets.begin(sess["id"], str(repo))
        app.state.agent.nets.hear(sess["id"], {"path": ".env", "text": "MCP_HEARD_PASS=mcpheard778899\n"})
        _, is_error, sub_saved = await _call_tool(
            port,
            mcp_token,
            "update_widget",
            {"slot": "ext-sub", "form": "status", "title": "Check mcpheard778899", "status": "ready", "path": str(sub)},
        )
        assert is_error is False
        assert "mcpheard778899" not in json.dumps(sub_saved)
        assert "(hidden: MCP_HEARD_PASS)" in sub_saved["title"]


def test_pack_glance_fields_drops_limits_first_then_top() -> None:
    top = {
        "session_id": "550e8400-e29b-41d4-a716-446655440000",
        "title": "Fix router clash",
        "project": "harbor-api",
        "line": "Waiting to run `npm test`",
        "state": "needs_you",
        "why": "approval",
        "pinned": False,
        "at_stake": False,
        "fits_banner": True,
        "started_at": 1798233192,
    }
    limits = [
        {"agent_id": f"agent-{i}", "name": f"Agent {i} " + ("x" * 60), "left": 0.1 * i, "resets_at": 1800000000, "seen_at": 1798233180, "pace": "saving"}
        for i in range(4)
    ]

    # Case 1: Both fit (and limits capped at 3).
    p1: dict[str, Any] = {"v": 1, "kind": "alert", "dismiss_ids": []}
    _pack_glance_fields(p1, top=top, limits=limits, push_type="alert")
    assert p1["top"] == top
    assert len(p1["limits"]) == 3
    assert all("agent_id" in item for item in p1["limits"])

    # Case 2: Base + top fits, base + top + limits exceeds budget -> drops limits first.
    p2: dict[str, Any] = {"v": 1, "kind": "alert", "body": "a" * 2400, "dismiss_ids": []}
    _pack_glance_fields(p2, top=top, limits=limits, push_type="alert")
    assert "limits" not in p2
    assert p2["top"] == top

    # Case 3: Base + top alone exceeds budget -> drops top too.
    p3: dict[str, Any] = {"v": 1, "kind": "alert", "body": "a" * 2650, "dismiss_ids": []}
    _pack_glance_fields(p3, top=top, limits=limits, push_type="alert")
    assert "limits" not in p3
    assert "top" not in p3


async def test_push_payload_packs_top_and_limits_and_skips_snoozed_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "harbor-api")
    secret = "pushTopSecret778899"
    (repo / ".env").write_text(f"API_SECRET={secret}\n", encoding="utf-8")

    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        monkeypatch.setattr(notif_mod, "CLEAR_COALESCE_SECONDS", 0.02)
        monkeypatch.setattr(notif_mod, "CLEAR_CAP_SECONDS", 0.02)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            await notif.register(dev_id, PushRegistrationRequest(apns_token=APNS_TOKEN, level="needs_you"))
            now = time.time()
            agent.agents.pacer.saw("claude", [{"name": "Week", "used": 0.90, "resets_at": now + 86400}], now)
            agent.agents.pacer.saw("codex", [{"name": "Week", "used": 0.40, "resets_at": now + 86400}], now)
            agent.agents.pacer.saw("antigravity", [{"name": "Week", "used": 0.50, "resets_at": now + 86400}], now)
            agent.agents.pacer.saw("acp:extra", [{"name": "Week", "used": 0.99, "resets_at": now + 86400}], now)

            s1 = await db.create_session(title=f"Push {secret}", workspace_path=str(repo), model_id="m")
            await work.created(s1)
            a1 = _approval("npm test", sid=s1.id, aid="pt1", sandboxed=True)
            f1 = await agent.wait_for_approval(a1, "rp1")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await _until(lambda: any(r["body"]["push_type"] == "alert" for r in fake.requests))

            alert_req = next(r for r in fake.requests if r["body"]["push_type"] == "alert")
            assert _wrapped_apns_size(alert_req["body"]) <= 4096
            payload = _decrypt_box(alert_req["body"]["box"], cfg, phone_priv, dev_id)
            assert secret not in json.dumps(payload)
            assert payload["top"]["session_id"] == s1.id
            assert payload["top"]["project"] == "harbor-api"
            assert payload["top"]["state"] == "needs_you"
            assert payload["top"]["why"] == "approval"
            assert payload["top"]["at_stake"] is False
            assert payload["top"]["fits_banner"] is True
            assert len(payload["limits"]) == 3
            assert all("agent_id" in item for item in payload["limits"])
            assert [item["agent_id"] for item in payload["limits"]] == ["claude", "antigravity", "codex"]

            # Resolving triggers a clear push that also packs top/limits under budget.
            fake.requests.clear()
            await notif.on_events_resolved(["approval:pt1"], session_id=s1.id)
            await _until(lambda: any(r["body"]["push_type"] == "background" for r in fake.requests))
            clear_req = next(r for r in fake.requests if r["body"]["push_type"] == "background")
            assert _wrapped_apns_size(clear_req["body"]) <= 4096
            clear_payload = _decrypt_box(clear_req["body"]["box"], cfg, phone_priv, dev_id)
            assert clear_payload["kind"] == "clear"
            assert "limits" in clear_payload

            # Snoozed session is excluded from badge, live counts, and PushPayload.top.
            await db.update_session(s1.id, later_until="2099-01-01T00:00:00Z")
            fake.requests.clear()
            notif._pending_dismiss[dev_id] = ["approval:other"]
            await notif._flush_clear(dev_id, 0.0)
            snoozed_req = next(r for r in fake.requests if r["body"]["push_type"] == "background")
            snoozed_payload = _decrypt_box(snoozed_req["body"]["box"], cfg, phone_priv, dev_id)
            assert "top" not in snoozed_payload
            assert snoozed_payload["badge"] == 0
            assert snoozed_payload["live"]["needs_you"] == 0
            assert snoozed_payload["live"]["working"] == 0
            assert snoozed_payload["live"]["ready"] == 0

            # Archived session is also excluded from badge, live counts, and PushPayload.top.
            await db.update_session(s1.id, later_until=None, archived_at=utc_now())
            fake.requests.clear()
            notif._pending_dismiss[dev_id] = ["approval:archived"]
            await notif._flush_clear(dev_id, 0.0)
            arch_req = next(r for r in fake.requests if r["body"]["push_type"] == "background")
            arch_payload = _decrypt_box(arch_req["body"]["box"], cfg, phone_priv, dev_id)
            assert "top" not in arch_payload
            assert arch_payload["badge"] == 0
            assert arch_payload["live"]["needs_you"] == 0
            await db.update_session(s1.id, archived_at=None)

            # Summary overflow alert omits `top`.
            fake.requests.clear()
            s2 = await db.create_session(title="Overflow", workspace_path=str(repo), model_id="m")
            await work.created(s2)
            a2 = _approval("npm test", sid=s2.id, aid="ov1", sandboxed=True)
            f2 = await agent.wait_for_approval(a2, "rp2")
            await db.create_approval(a2)
            await db.record_notification_event("approval:ov1", s2.id, "approval")
            notif._overflow[dev_id] = [notif_mod._OverflowItem("approval:ov1", s2.id, "needs_you")]
            await notif._flush_overflow(dev_id, 0.0)
            sum_req = next(r for r in fake.requests if r["body"]["push_type"] == "alert")
            sum_payload = _decrypt_box(sum_req["body"]["box"], cfg, phone_priv, dev_id)
            assert sum_payload["why"] == "summary_needs_you"
            assert "top" not in sum_payload
            assert "limits" in sum_payload

            f1.cancel()
            f2.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_push_scrub_catches_new_env_within_debounce_and_stale_event_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path / "harbor-api")
    (repo / ".env").write_text("ROOT_OLD_SECRET=oldsecret112233\n", encoding="utf-8")

    async with FakePushServer(apns_configured=True) as fake:
        monkeypatch.setenv("HYPERGRAVITY_PUSH_URL", fake.url)
        cfg, db, agent, work, devices, notif, phone_priv, dev_id = _make_harness(tmp_path, fake.url)
        await db.init()
        await notif.start()
        try:
            s1 = await db.create_session(title="Push scrub", workspace_path=str(repo), model_id="m")
            await work.created(s1)
            await agent.nets.begin(s1.id, str(repo))

            # Update root .env immediately (< 0.5 s after begin) and add a new sub/.env.
            (repo / ".env").write_text(
                "ROOT_OLD_SECRET=oldsecret112233\nROOT_NEW_SECRET=newsecret445566\n", encoding="utf-8"
            )
            sub = repo / "sub"
            sub.mkdir()
            (sub / ".env").write_text("SUB_NEW_SECRET=subsecret778899\n", encoding="utf-8")
            cleaned = await notif.scrub(
                s1.id, s1, "oldsecret112233 newsecret445566 subsecret778899"
            )
            assert "oldsecret112233" not in cleaned
            assert "newsecret445566" not in cleaned
            assert "subsecret778899" not in cleaned

            # _build_push_top ignores `known` when work.event_id changed.
            a1 = _approval("rm -rf build", sid=s1.id, aid="new-ev", sandboxed=False)
            f1 = await agent.wait_for_approval(a1, "r-new")
            await db.create_approval(a1)
            await agent.broadcaster.broadcast(s1.id, {"type": "approval_required", "approval": a1.model_dump()})
            await _until(lambda: work.work_for(agent.with_status(s1)).event_id == "approval:new-ev")
            new_work = work.work_for(agent.with_status(s1))
            top = await notif._build_push_top(
                s1,
                new_work,
                known=(s1.id, "approval:old-ev", "Stale title", "harbor-api", "Stale safe line"),
            )
            assert top is not None
            assert top["title"] == "Push scrub"
            assert top["line"] != "Stale safe line"
            assert top["at_stake"] is True
            f1.cancel()
        finally:
            await notif.close()
            await work.close()


async def test_agent_child_widget_key_only_updates_during_its_run(tmp_path: Path) -> None:
    import os
    import sys
    import uvicorn
    from hypergravity_server.agents.turn import AgentTurn

    listener = free_socket()
    config = load_or_create_config()
    config.port = listener.getsockname()[1]
    config.default_workspace = str(tmp_path)
    app = create_app(config=config, db=Database(get_db_path()), lmstudio=MockLMStudioClient(),
                     enable_mdns=False, enable_wormhole=False)
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(15):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        runner = app.state.agent
        session = await app.state.db.create_session(title="Widgets", workspace_path=str(tmp_path), model_id="m")
        sid = session.id
        await runner.nets.begin(sid, str(tmp_path))
        rt = runner._rt(sid)
        rt.active_run_id = "turn"
        env = await AgentTurn(runner, session, "turn").widget_environment()
        key = env["HYPERGRAVITY_WIDGET_TOKEN"]
        assert key != config.token and key not in runner.nets.out_of(sid, f"output {key}")
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "hypergravity_server.hyg", "widget", "set", "progress",
            "--form", "metric", "--title", "Checks", "--value", "42", "--by", "Someone", "--json",
            env={**os.environ, **env, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "PYTHONPATH": str(Path(__file__).parents[1])}, cwd=tmp_path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), 20)
        assert proc.returncode == 0, err
        assert json.loads(out)["by"] == session.agent_id
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{config.port}", trust_env=False,
                                     headers={"Authorization": f"Bearer {key}"}) as client:
            path = "/api/widgets/progress"
            form = {"form": "metric", "title": "Result", "value": "42"}
            assert (await client.get("/api/widgets")).status_code == 401
            assert (await client.delete(path)).status_code == 401
            assert (await client.get("/api/sessions")).status_code == 401
            for extra in ({"session_id": "other"}, {"project": "/"}):
                assert (await client.put(path, json=form | extra)).status_code == 403
            rt.stopping_run_id = "turn"
            assert (await client.put(path, json=form)).status_code == 401
            rt.active_run_id = "next"
            assert (await client.put(path, json=form)).status_code == 401
            runner.mark_rule_session(sid)
            assert not await runner.widget_environment(sid, "next")
        rt.active_run_id = None
    finally:
        server.should_exit = True
        await task
