"""Tests for rules API routes, suggestions, holds, webhook secrets, and suggest_rule tool."""

from __future__ import annotations

import asyncio
import json
import secrets
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
# Import main before helpers touching git_work to avoid the git_work/agents import cycle.
from hypergravity_server.main import create_app

from office import make_repo, own_surroundings  # noqa: F401
from phone import DoorPhone, Keys
from test_channel import free_socket

from hypergravity_server import words
from hypergravity_server.agents.bridge import (
    PROXY_TOOL_NAMES,
    SUGGEST_RULE_TOOL_NAME,
    _proxy_tool_definitions,
    _valid_proxy_args,
)
from hypergravity_server.agents.external_mcp import EXTERNAL_MCP_TOOLS
from hypergravity_server.callers import FROM_AN_AGENT, Callers
from hypergravity_server.config import ServerConfig, decode_key, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.files import keeping
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.rights import route_scopes
from hypergravity_server.rules_api import record_agent_suggestion
from hypergravity_server.rules_file import DEFAULT_MAX_MINUTES, format_rule_toml, rule_from_dict
from hypergravity_server.rules_runner import canonical_payload_sha256
from hypergravity_server.tools import (
    ALL_TOOLS,
    APPROVAL_REQUIRED_TOOLS,
    READ_ONLY_TOOLS,
    TOOL_DEFINITIONS,
    build_tool_preview,
    validate_tool_arguments,
)

KEY = "test-rules-api-token"
ENV_SECRET = "superSecretEnvVal2026"
SECRET_ASSIGN = "API_KEY=sk_live_abcdefghijkl123456"


def _make_app(
    tmp_path: Path,
    *,
    listener: Any = None,
    callers: Callers | None = None,
) -> Any:
    cfg = (
        load_or_create_config()
        if listener is not None
        else ServerConfig(token=KEY, default_workspace=str(tmp_path))
    )
    cfg.default_workspace = str(tmp_path)
    return create_app(
        config=cfg,
        db=Database(tmp_path / "home" / "rules.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
        network=listener,
        callers=callers,
    )


def _schedule_spec(
    slug: str = "triage-issues",
    *,
    name: str = "Triage issues",
    mode: str = "agent",
    commands: list[str] | None = None,
    paths: list[str] | None = None,
    project_rel: str = ".",
    max_minutes: int = 15,
    max_tokens: int = 100_000,
    max_runs_per_day: int = 6,
    time_text: str = "08:00",
    days: list[str] | None = None,
    steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "schema": 1,
        "id": slug,
        "name": name,
        "sentence": "Every weekday at 8, inspect new issues.",
        "when": {
            "kind": "schedule",
            "days": days or ["mon", "tue", "wed", "thu", "fri"],
            "time": time_text,
            "zone": "America/Denver",
            "missed_policy": "once",
        },
        "where": {"project_rel": project_rel, "session": "new", "copy": True},
        "who": {"agent": "local", "model": "default", "effort": "medium"},
        "may_do": {
            "mode": mode,
            "commands": commands or [],
            "paths": paths or [],
        },
        "stop": {
            "max_minutes": max_minutes,
            "max_tokens": max_tokens,
            "max_runs_per_day": max_runs_per_day,
            "max_consecutive_failures": 3,
        },
        "steps": steps
        or [
            {
                "id": "inspect",
                "kind": "agent",
                "effect": "read_only",
                "prompt": "Summarize new bug issues.",
            }
        ],
    }


def _webhook_spec(slug: str = "deploy-hook") -> dict[str, Any]:
    return {
        "schema": 1,
        "id": slug,
        "name": "Deploy hook",
        "sentence": "When a web message arrives, check status.",
        "when": {"kind": "webhook", "scheme": "hmac_v1", "accept_queued": False, "filters": []},
        "where": {"project_rel": ".", "session": "new", "copy": True},
        "who": {"agent": "local", "model": "default", "effort": "medium"},
        "may_do": {"mode": "ask", "commands": [], "paths": []},
        "stop": {
            "max_minutes": 15,
            "max_tokens": 100_000,
            "max_runs_per_day": 6,
            "max_consecutive_failures": 3,
        },
        "steps": [
            {
                "id": "summarize",
                "kind": "agent",
                "effect": "read_only",
                "prompt": "Summarize the web message.",
            }
        ],
    }


def test_route_scopes_and_unshadowed_order(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    expected = {
        ("GET", "/api/rules"): ["look"],
        ("POST", "/api/rules/pause-all"): ["answer"],
        ("POST", "/api/rules/preview"): ["look"],
        ("GET", "/api/rules/suggestions"): ["look"],
        ("POST", "/api/rules/suggestions"): ["mac_only"],
        ("POST", "/api/rules/suggestions/{suggestion_id}/accept"): ["all"],
        ("POST", "/api/rules/suggestions/{suggestion_id}/snooze"): ["answer"],
        ("POST", "/api/rules/suggestions/{suggestion_id}/never"): ["answer"],
        ("DELETE", "/api/rules/suggestions/{suggestion_id}"): ["answer"],
        ("POST", "/api/rules"): ["all"],
        ("GET", "/api/rules/{rule_id}"): ["look"],
        ("PATCH", "/api/rules/{rule_id}"): ["all"],
        ("DELETE", "/api/rules/{rule_id}"): ["all"],
        ("POST", "/api/rules/{rule_id}/enable"): ["answer"],
        ("POST", "/api/rules/{rule_id}/run"): ["all"],
        ("GET", "/api/rules/{rule_id}/runs"): ["look"],
        ("POST", "/api/rules/{rule_id}/steps/{step_run_id}/decide"): ["answer"],
        ("POST", "/api/rules/{rule_id}/hook/rotate"): ["mac_only"],
    }
    found: dict[tuple[str, str], list[str]] = {}
    ordered_paths: list[str] = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/rules"):
            continue
        ordered_paths.append(path)
        for method in getattr(route, "methods", ()):
            found[(method, path)] = route_scopes(route)

    assert found == expected
    detail_idx = ordered_paths.index("/api/rules/{rule_id}")
    for literal in (
        "/api/rules/pause-all",
        "/api/rules/preview",
        "/api/rules/suggestions",
        "/api/rules/suggestions/{suggestion_id}/accept",
        "/api/rules/suggestions/{suggestion_id}/snooze",
        "/api/rules/suggestions/{suggestion_id}/never",
    ):
        assert ordered_paths.index(literal) < detail_idx

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        sug_resp = client.get("/api/rules/suggestions")
        assert sug_resp.status_code == 200
        assert sug_resp.json() == {"suggestions": []}
        missing_rule = client.get("/api/rules/missing-rule")
        assert missing_rule.status_code == 404


def test_callers_403_blocks_agent_on_rule_routes(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    callers = AsyncMock(spec=Callers)
    callers.problem.return_value = FROM_AN_AGENT
    app = _make_app(tmp_path, callers=callers)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        for method, path, body in (
            ("GET", "/api/rules", None),
            ("POST", "/api/rules/pause-all", {"paused": True}),
            ("POST", "/api/rules/preview", {"sentence": "Daily at 8, check issues"}),
            (
                "POST",
                "/api/rules/suggestions",
                {
                    "source": "agent",
                    "project_path": str(repo),
                    "target": "agents_md",
                    "sentence": "Use single quotes.",
                    "draft_content": "- Use single quotes.",
                },
            ),
            ("POST", "/api/rules", {"project_path": str(repo), "spec": _schedule_spec(), "confirm": True}),
            ("POST", "/api/rules/triage-issues/enable", {"enabled": True, "expected_hash": "x"}),
            ("POST", "/api/rules/triage-issues/run", {"confirm": True}),
            ("DELETE", "/api/rules/triage-issues", {"confirm": True}),
            ("POST", "/api/rules/triage-issues/hook/rotate", None),
        ):
            resp = client.request(method, path, json=body)
            assert resp.status_code == 403, (method, path)
            assert resp.json() == {"detail": FROM_AN_AGENT}


def test_phone_known_project_guard_and_filtered_suggestions(tmp_path: Path) -> None:
    known_repo = make_repo(tmp_path / "known")
    unknown_repo = make_repo(tmp_path / "unknown")
    listener = free_socket()
    port = listener.getsockname()[1]
    app = _make_app(tmp_path, listener=listener)

    async def run() -> None:
        async with app.router.lifespan_context(app):
            await app.state.db.create_session(
                title="Known", workspace_path=str(known_repo), model_id="default"
            )
            store = app.state.rules_store
            await store.create_suggestion(
                source="correction",
                project_path=str(known_repo.resolve()),
                fingerprint="fp-known",
                target="agents_md",
                sentence="Use single quotes in tests.",
                draft_content="- Use single quotes in tests.",
                evidence_json={"sessions": 3},
            )
            await store.create_suggestion(
                source="correction",
                project_path=str(unknown_repo.resolve()),
                fingerprint="fp-unknown",
                target="agents_md",
                sentence="Keep handlers short.",
                draft_content="- Keep handlers short.",
                evidence_json={"sessions": 3},
            )
            book = app.state.devices
            phone = await DoorPhone.connect(
                Keys(decode_key(book.public_key), decode_key(book.invite(rights="look"))),
                port,
            )
            try:
                blocked = await phone.get(f"/api/rules/suggestions?path={unknown_repo}")
                assert blocked.status == 403
                assert blocked.json() == {"detail": words.NO_KNOWN_PROJECT}

                allowed = await phone.get(f"/api/rules/suggestions?path={known_repo}")
                assert allowed.status == 200
                assert [s["fingerprint"] for s in allowed.json()["suggestions"]] == ["fp-known"]

                unfiltered = await phone.get("/api/rules/suggestions")
                assert unfiltered.status == 200
                assert [s["fingerprint"] for s in unfiltered.json()["suggestions"]] == ["fp-known"]

                listed = await phone.get("/api/rules")
                assert listed.status == 200
                assert [s["fingerprint"] for s in listed.json()["suggestions"]] == ["fp-known"]
            finally:
                await phone.leave()

    asyncio.run(run())


def test_preview_create_enable_widening_and_phone_restrictions(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    (repo / ".env").write_text(f"APP_SECRET={ENV_SECRET}\n")
    listener = free_socket()
    port = listener.getsockname()[1]
    app = _make_app(tmp_path, listener=listener)

    async def run() -> None:
        async with app.router.lifespan_context(app):
            await app.state.db.create_session(
                title="Proj", workspace_path=str(repo), model_id="default"
            )
            mac_headers = {"Authorization": f"Bearer {app.state.config.token}"}
            import httpx

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
                base_url="http://mac",
                headers=mac_headers,
            ) as mac:
                prev = await mac.post(
                    "/api/rules/preview",
                    json={
                        "sentence": "Every weekday at 8, inspect new issues.",
                        "project_path": str(repo),
                        "zone": "America/Denver",
                    },
                )
                assert prev.status_code == 200
                pdata = prev.json()
                assert pdata["recognized"] is True
                assert len(pdata["last_three_runs"]) == 3
                assert "dst_note" in pdata

                bad_prev = await mac.post(
                    "/api/rules/preview",
                    json={"sentence": f"Check {ENV_SECRET}", "project_path": str(repo)},
                )
                assert bad_prev.status_code == 422

                unconfirmed = await mac.post(
                    "/api/rules",
                    json={"project_path": str(repo), "spec": _schedule_spec(), "confirm": False},
                )
                assert unconfirmed.status_code == 400

                created = await mac.post(
                    "/api/rules",
                    json={"project_path": str(repo), "spec": _schedule_spec(), "confirm": True},
                )
                assert created.status_code == 200
                rule = created.json()
                assert rule["enabled"] is False
                assert rule["enabled_hash"] is None
                rule_hash_v1 = rule["current_hash"]
                assert (repo / ".hypergravity" / "rules" / "triage-issues.toml").is_file()

                dup = await mac.post(
                    "/api/rules",
                    json={"project_path": str(repo), "spec": _schedule_spec(), "confirm": True},
                )
                assert dup.status_code == 409

                book = app.state.devices
                phone_all = await DoorPhone.connect(
                    Keys(decode_key(book.public_key), decode_key(book.invite(rights="all"))),
                    port,
                )
                try:
                    # Phone cannot enable an unapproved rule.
                    deny_en = await phone_all.request(
                        "POST",
                        "/api/rules/triage-issues/enable",
                        json={"enabled": True, "expected_hash": rule_hash_v1},
                    )
                    assert deny_en.status == 403

                    # Phone cannot create a rule with commands, paths, project_rel, or larger budgets.
                    for bad_spec in (
                        _schedule_spec("cmd-rule", commands=["pytest"]),
                        _schedule_spec("path-rule", paths=["src/"]),
                        _schedule_spec("rel-rule", project_rel="sub"),
                        _schedule_spec("bud-rule", max_minutes=DEFAULT_MAX_MINUTES + 1),
                        _webhook_spec("hook-rule"),
                    ):
                        res = await phone_all.request(
                            "POST",
                            "/api/rules",
                            json={"project_path": str(repo), "spec": bad_spec, "confirm": True},
                        )
                        assert res.status == 403, bad_spec["id"]

                    # Hash mismatch on Mac fails with 409.
                    bad_hash = await mac.post(
                        "/api/rules/triage-issues/enable",
                        json={"enabled": True, "expected_hash": "0" * 64},
                    )
                    assert bad_hash.status_code == 409

                    enabled = await mac.post(
                        "/api/rules/triage-issues/enable",
                        json={"enabled": True, "expected_hash": rule_hash_v1},
                    )
                    assert enabled.status_code == 200
                    assert enabled.json()["enabled"] is True
                    assert enabled.json()["enabled_hash"] == rule_hash_v1

                    # Phone may edit schedule time without pausing the rule.
                    sched_edit = _schedule_spec(time_text="09:30")
                    patched_sched = await phone_all.request(
                        "PATCH",
                        "/api/rules/triage-issues",
                        json={"spec": sched_edit, "expected_hash": rule_hash_v1, "confirm": True},
                    )
                    assert patched_sched.status == 200
                    p_sched = patched_sched.json()
                    assert p_sched["widened"] is False
                    assert p_sched["enabled"] is True
                    hash_v2 = p_sched["current_hash"]
                    assert p_sched["enabled_hash"] == hash_v2

                    # Phone cannot add commands or raise budgets via PATCH.
                    for forbidden in (
                        _schedule_spec(time_text="09:30", commands=["pytest"]),
                        _schedule_spec(time_text="09:30", paths=["src/"]),
                        _schedule_spec(time_text="09:30", max_minutes=45),
                    ):
                        res = await phone_all.request(
                            "PATCH",
                            "/api/rules/triage-issues",
                            json={"spec": forbidden, "expected_hash": hash_v2, "confirm": True},
                        )
                        assert res.status == 403

                    # Widening an enabled rule pauses it as file_changed without refreshing enabled_hash.
                    widened_spec = _schedule_spec(time_text="09:30", commands=["pytest"])
                    patched_wide = await mac.patch(
                        "/api/rules/triage-issues",
                        json={"spec": widened_spec, "expected_hash": hash_v2, "confirm": True},
                    )
                    assert patched_wide.status_code == 200
                    pw = patched_wide.json()
                    assert pw["widened"] is True
                    assert pw["enabled"] is False
                    assert pw["paused_reason"] == "file_changed"
                    assert pw["enabled_hash"] == hash_v2
                    assert pw["diff"] and "pytest" in pw["diff"]

                    detail = await mac.get("/api/rules/triage-issues")
                    assert detail.status_code == 200
                    assert detail.json()["file_changed"] is True
                    assert detail.json()["diff"] and "pytest" in detail.json()["diff"]

                    # Phone cannot re-enable a file_changed rule even with the new hash.
                    deny_wide = await phone_all.request(
                        "POST",
                        "/api/rules/triage-issues/enable",
                        json={"enabled": True, "expected_hash": pw["current_hash"]},
                    )
                    assert deny_wide.status == 403

                    # Delete keeps TOML by default, removes it when remove_file=True.
                    keep_del = await mac.request(
                        "DELETE",
                        "/api/rules/triage-issues",
                        json={"confirm": True, "remove_file": False},
                    )
                    assert keep_del.status_code == 200
                    assert keep_del.json()["removed_file"] is False
                    assert (repo / ".hypergravity" / "rules" / "triage-issues.toml").is_file()

                    re_created = await mac.post(
                        "/api/rules",
                        json={"project_path": str(repo), "spec": _schedule_spec("other-rule"), "confirm": True},
                    )
                    assert re_created.status_code == 200
                    rem_del = await mac.request(
                        "DELETE",
                        "/api/rules/other-rule",
                        json={"confirm": True, "remove_file": True},
                    )
                    assert rem_del.status_code == 200
                    assert rem_del.json()["removed_file"] is True
                    assert not (repo / ".hypergravity" / "rules" / "other-rule.toml").exists()
                finally:
                    await phone_all.leave()

    asyncio.run(run())


def test_webhook_secret_503_no_store_rotation_and_run_scrubbing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "proj")
    (repo / ".env").write_text(f"APP_SECRET={ENV_SECRET}\n")
    app = _make_app(tmp_path)
    mac_key = secrets.token_bytes(32)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"

        # Missing Mac Keychain key returns 503 and writes no file or state.
        monkeypatch.setattr(keeping, "key_of_this_mac", lambda create=True: None)
        no_key = client.post(
            "/api/rules",
            json={"project_path": str(repo), "spec": _webhook_spec(), "confirm": True},
        )
        assert no_key.status_code == 503
        assert no_key.json() == {"detail": words.RULE_KEY_UNAVAILABLE}
        assert not (repo / ".hypergravity" / "rules" / "deploy-hook.toml").exists()

        monkeypatch.setattr(keeping, "key_of_this_mac", lambda create=True: mac_key)
        created = client.post(
            "/api/rules",
            json={"project_path": str(repo), "spec": _webhook_spec(), "confirm": True},
        )
        assert created.status_code == 200
        assert created.headers["cache-control"] == "no-store"
        body = created.json()
        first_secret = body["webhook_secret"]
        hook_id = body["hook_id"]
        assert first_secret and hook_id

        # GET never leaks webhook_secret.
        detail = client.get("/api/rules/deploy-hook")
        assert detail.status_code == 200
        assert "webhook_secret" not in detail.json()
        assert first_secret not in json.dumps(detail.json())
        assert detail.json()["has_webhook_secret"] is True

        # Seed a delivery row and a run containing both .env and webhook secrets.
        assert client.portal is not None

        async def seed() -> None:
            store = app.state.rules_store
            assert await store.record_delivery(hook_id, "deliv-1")
            run = await store.create_run(
                owner_kind="rule",
                owner_id="deploy-hook",
                rule_id="deploy-hook",
                trigger_kind="webhook",
                state="succeeded",
                has_result=True,
                summary=f"Saw {ENV_SECRET} and {first_secret}",
            )
            step = await store.begin_step(
                run_id=str(run["run_id"]),
                owner_kind="rule",
                owner_id="deploy-hook",
                step_id="summarize",
                attempt=1,
                kind="agent",
                effect="read_only",
                state="succeeded",
            )
            await store.update_step(
                str(step["step_run_id"]),
                result_json={"echo": f"{first_secret} {ENV_SECRET}"},
                error=None,
            )

        client.portal.call(seed)

        runs_resp = client.get("/api/rules/deploy-hook/runs")
        assert runs_resp.status_code == 200
        assert runs_resp.headers["cache-control"] == "no-store"
        raw_runs = json.dumps(runs_resp.json())
        assert ENV_SECRET not in raw_runs
        assert first_secret not in raw_runs

        # Rotation clears rule_deliveries and returns a fresh secret with no-store.
        rotated = client.post("/api/rules/deploy-hook/hook/rotate")
        assert rotated.status_code == 200
        assert rotated.headers["cache-control"] == "no-store"
        second_secret = rotated.json()["webhook_secret"]
        assert second_secret != first_secret
        assert client.portal.call(app.state.rules_store.has_delivery, hook_id, "deliv-1") is False

        # When key disappears later, rotate returns 503.
        monkeypatch.setattr(keeping, "key_of_this_mac", lambda create=True: None)
        rot_503 = client.post("/api/rules/deploy-hook/hook/rotate")
        assert rot_503.status_code == 503


def test_suggestions_claude_fallback_secret_check_snooze_never_and_events(
    tmp_path: Path,
) -> None:
    repo = make_repo(tmp_path / "proj")
    (repo / ".env").write_text(f"APP_SECRET={ENV_SECRET}\n")
    claude_md = repo / "CLAUDE.md"
    claude_md.write_text("# Existing instructions\n")
    app = _make_app(tmp_path)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        with client.websocket_connect(
            "/ws/events", headers={"Authorization": f"Bearer {KEY}"}
        ) as ws:
            # Secret-shaped suggestion is refused with 422.
            bad_create = client.post(
                "/api/rules/suggestions",
                json={
                    "source": "agent",
                    "project_path": str(repo),
                    "target": "agents_md",
                    "sentence": f"Store {SECRET_ASSIGN}",
                    "draft_content": f"- {SECRET_ASSIGN}",
                },
            )
            assert bad_create.status_code == 422

            # Create an agents_md suggestion; with AGENTS.md absent, it targets CLAUDE.md.
            c1 = client.post(
                "/api/rules/suggestions",
                json={
                    "source": "correction",
                    "project_path": str(repo),
                    "target": "agents_md",
                    "fingerprint": "fp-quotes",
                    "sentence": "Use single quotes in tests.",
                    "draft_content": "- Use single quotes in tests.",
                    "evidence": {"sessions": 3},
                },
            )
            assert c1.status_code == 200
            ev1 = ws.receive_json()
            assert ev1["type"] == "rule_offer_updated"
            s1 = c1.json()["suggestion"]
            assert s1["target_file"] == "CLAUDE.md"
            claude_hash = s1["current_hash"]
            assert claude_hash

            # Reject edited sentence holding either a token pattern or a project .env value.
            for bad_sentence in (f"Always use {SECRET_ASSIGN}", f"Remember {ENV_SECRET}"):
                rej = client.post(
                    f"/api/rules/suggestions/{s1['id']}/accept",
                    json={
                        "confirm": True,
                        "expected_hash": claude_hash,
                        "sentence": bad_sentence,
                    },
                )
                assert rej.status_code == 422
            assert claude_md.read_text() == "# Existing instructions\n"

            # Wrong expected_hash returns 409.
            conflict = client.post(
                f"/api/rules/suggestions/{s1['id']}/accept",
                json={"confirm": True, "expected_hash": "0" * 64},
            )
            assert conflict.status_code == 409

            # Valid accept with edited sentence writes CLAUDE.md and emits rule_offer_updated.
            acc = client.post(
                f"/api/rules/suggestions/{s1['id']}/accept",
                json={
                    "confirm": True,
                    "expected_hash": claude_hash,
                    "sentence": "- Prefer single quotes in tests.",
                },
            )
            assert acc.status_code == 200
            assert acc.json()["target_file"] == "CLAUDE.md"
            assert acc.json()["backup_path"] is not None
            assert "- Prefer single quotes in tests." in claude_md.read_text()
            ev2 = ws.receive_json()
            assert ev2["type"] == "rule_offer_updated"
            assert ev2["suggestion"]["status"] == "accepted"

            # Rule suggestion accept writes .toml without auto-enabling.
            rule_toml = format_rule_toml(rule_from_dict(_schedule_spec("suggested-rule")))
            c_rule = client.post(
                "/api/rules/suggestions",
                json={
                    "source": "agent",
                    "project_path": str(repo),
                    "target": "rule",
                    "sentence": "Triage new issues on weekdays.",
                    "draft_content": rule_toml,
                },
            )
            assert c_rule.status_code == 200
            ws.receive_json()
            sr = c_rule.json()["suggestion"]
            acc_rule = client.post(
                f"/api/rules/suggestions/{sr['id']}/accept",
                json={"confirm": True, "expected_hash": None, "enable": False},
            )
            assert acc_rule.status_code == 200
            assert (repo / ".hypergravity" / "rules" / "suggested-rule.toml").is_file()
            assert acc_rule.json()["rule"]["enabled"] is False
            assert ws.receive_json()["type"] == "rule_offer_updated"

            # Snooze hides the suggestion for 14 days.
            c2 = client.post(
                "/api/rules/suggestions",
                json={
                    "source": "correction",
                    "project_path": str(repo),
                    "target": "agents_md",
                    "fingerprint": "fp-snooze",
                    "sentence": "Run ruff before commit.",
                    "draft_content": "- Run ruff before commit.",
                },
            )
            ws.receive_json()
            s2 = c2.json()["suggestion"]
            snz = client.post(f"/api/rules/suggestions/{s2['id']}/snooze", json={"days": 14})
            assert snz.status_code == 200
            assert snz.json()["suggestion"]["status"] == "snoozed"
            assert ws.receive_json()["type"] == "rule_offer_updated"
            assert client.get("/api/rules/suggestions").json()["suggestions"] == []

            # Never writes rule_dismissals and hides matching fingerprint even for new rows.
            c3 = client.post(
                "/api/rules/suggestions",
                json={
                    "source": "correction",
                    "project_path": str(repo),
                    "target": "agents_md",
                    "fingerprint": "fp-never",
                    "sentence": "Format markdown tables.",
                    "draft_content": "- Format markdown tables.",
                },
            )
            ws.receive_json()
            s3 = c3.json()["suggestion"]
            nev = client.post(f"/api/rules/suggestions/{s3['id']}/never")
            assert nev.status_code == 200
            assert ws.receive_json()["type"] == "rule_offer_updated"
            assert client.portal is not None
            dismissal = client.portal.call(
                app.state.rules_store.get_dismissal, str(repo.resolve()), "fp-never"
            )
            assert dismissal is not None
            assert dismissal["reason"] == "never"
            c3_dup = client.post(
                "/api/rules/suggestions",
                json={
                    "source": "correction",
                    "project_path": str(repo),
                    "target": "agents_md",
                    "fingerprint": "fp-never",
                    "sentence": "Format markdown tables again.",
                    "draft_content": "- Format markdown tables again.",
                },
            )
            ws.receive_json()
            assert c3_dup.status_code == 200
            assert client.get("/api/rules/suggestions").json()["suggestions"] == []

            # DELETE dismisses and emits rule_offer_updated.
            c4 = client.post(
                "/api/rules/suggestions",
                json={
                    "source": "agent",
                    "project_path": str(repo),
                    "target": "agents_md",
                    "sentence": "Add docstrings.",
                    "draft_content": "- Add docstrings.",
                },
            )
            ws.receive_json()
            s4 = c4.json()["suggestion"]
            deleted = client.delete(f"/api/rules/suggestions/{s4['id']}")
            assert deleted.status_code == 200
            assert ws.receive_json()["type"] == "rule_offer_updated"
            assert client.get("/api/rules/suggestions").json()["suggestions"] == []


def test_held_rule_steps_in_decisions_and_pause_all(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    listener = free_socket()
    port = listener.getsockname()[1]
    app = _make_app(tmp_path, listener=listener)

    async def run() -> None:
        async with app.router.lifespan_context(app):
            await app.state.db.create_session(
                title="Proj", workspace_path=str(repo), model_id="default"
            )
            store = app.state.rules_store
            spec_dict = _schedule_spec(
                "gated-rule",
                steps=[
                    {"id": "ask_mode", "kind": "ask", "effect": "read_only", "question": "Pick one?", "options": ["A", "B"]},
                    {"id": "push_pr", "kind": "gate", "effect": "external_once", "action": "push"},
                ],
            )
            import httpx

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
                base_url="http://mac",
                headers={"Authorization": f"Bearer {app.state.config.token}"},
            ) as mac:
                created = await mac.post(
                    "/api/rules",
                    json={"project_path": str(repo), "spec": spec_dict, "confirm": True},
                )
                assert created.status_code == 200
                run_row = await store.create_run(
                    owner_kind="rule",
                    owner_id="gated-rule",
                    rule_id="gated-rule",
                    trigger_kind="manual",
                    state="waiting_approval",
                    has_result=True,
                    summary="Waiting to push",
                )
                payload = {"action": "push", "rule_id": "gated-rule"}
                _, sha = canonical_payload_sha256(payload)
                gate_step = await store.begin_step(
                    run_id=str(run_row["run_id"]),
                    owner_kind="rule",
                    owner_id="gated-rule",
                    step_id="push_pr",
                    attempt=1,
                    kind="gate",
                    effect="external_once",
                    state="waiting_approval",
                    payload_sha256=sha,
                )
                await store.update_step(str(gate_step["step_run_id"]), result_json={"payload": payload})

                dec = await mac.get("/api/decisions")
                assert dec.status_code == 200
                items = dec.json()["items"]
                assert len(items) == 1
                item = items[0]
                assert item["rule_id"] == "gated-rule"
                assert item["step_run_id"] == gate_step["step_run_id"]
                assert item["payload_sha256"] == sha
                assert item["effect"] == "external_once"
                assert item["can_decide"] is False

                rules_list = await mac.get("/api/rules")
                assert rules_list.status_code == 200
                assert len(rules_list.json()["waiting"]) == 1

                book = app.state.devices
                phone_answer = await DoorPhone.connect(
                    Keys(decode_key(book.public_key), decode_key(book.invite(rights="answer"))),
                    port,
                )
                try:
                    # `answer` rights cannot allow an `external_once` step, but can deny it.
                    allow_denied = await phone_answer.request(
                        "POST",
                        f"/api/rules/gated-rule/steps/{gate_step['step_run_id']}/decide",
                        json={"decision": "allow", "payload_sha256": sha},
                    )
                    assert allow_denied.status == 403

                    denied = await phone_answer.request(
                        "POST",
                        f"/api/rules/gated-rule/steps/{gate_step['step_run_id']}/decide",
                        json={"decision": "deny", "payload_sha256": sha},
                    )
                    assert denied.status == 200
                    assert denied.json()["run"]["state"] == "cancelled"

                    paused = await phone_answer.request(
                        "POST",
                        "/api/rules/pause-all",
                        json={"paused": True},
                    )
                    assert paused.status == 200
                    assert paused.json()["paused_all"] is True
                finally:
                    await phone_answer.leave()

                after = await mac.get("/api/rules")
                assert after.json()["paused_all"] is True
                assert after.json()["counts"]["summary"] == words.RULE_SUMMARY_ALL_STOPPED

    asyncio.run(run())


def test_suggest_rule_tool_31_bridge_and_external_mcp() -> None:
    assert len(TOOL_DEFINITIONS) == 31
    last_tool = TOOL_DEFINITIONS[-1]["function"]
    assert last_tool["name"] == "suggest_rule"
    assert "suggest_rule" in READ_ONLY_TOOLS
    assert "suggest_rule" in ALL_TOOLS
    assert "suggest_rule" not in APPROVAL_REQUIRED_TOOLS

    validated = validate_tool_arguments(
        "suggest_rule",
        {
            "sentence": "Every Monday at 9, summarize open PRs.",
            "target": "rule",
            "draft_content": "",
            "reason": "Saves morning triage time.",
        },
    )
    assert validated["target"] == "rule"
    preview = build_tool_preview("/tmp", "suggest_rule", validated)
    assert "Every Monday at 9" in preview.summary

    for bad_args in (
        {"sentence": ""},
        {"sentence": f"Keep {SECRET_ASSIGN}"},
        {"sentence": "Valid rule.", "target": "other"},
        {"sentence": "Valid rule.", "draft_content": f"key={SECRET_ASSIGN}"},
        {"sentence": "Valid rule.\x07"},
    ):
        with pytest.raises(ValueError):
            validate_tool_arguments("suggest_rule", bad_args)

    assert SUGGEST_RULE_TOOL_NAME in PROXY_TOOL_NAMES
    bridge_defs = _proxy_tool_definitions()
    bridge_tool = next(item for item in bridge_defs if item["name"] == SUGGEST_RULE_TOOL_NAME)
    assert bridge_tool["annotations"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "openWorldHint": False,
    }
    assert _valid_proxy_args(SUGGEST_RULE_TOOL_NAME, {"sentence": "Use single quotes."}) is True
    assert _valid_proxy_args(SUGGEST_RULE_TOOL_NAME, {"sentence": f"Use {SECRET_ASSIGN}"}) is False
    assert _valid_proxy_args(SUGGEST_RULE_TOOL_NAME, {"sentence": "Valid.", "target": "bad"}) is False

    assert SUGGEST_RULE_TOOL_NAME not in EXTERNAL_MCP_TOOLS
    assert len(EXTERNAL_MCP_TOOLS) == 7


def test_record_agent_suggestion_saves_and_rejects_secrets(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    (repo / ".env").write_text(f"APP_SECRET={ENV_SECRET}\n")
    app = _make_app(tmp_path)

    async def run() -> None:
        async with app.router.lifespan_context(app):
            emitted: list[dict[str, Any]] = []

            async def spy_emit(event: dict[str, Any]) -> None:
                emitted.append(event)

            saved = await record_agent_suggestion(
                app.state.rules_store,
                str(repo),
                {
                    "sentence": "Run pytest before merging.",
                    "target": "agents_md",
                    "draft_content": "- Run pytest before merging.",
                    "reason": "Catches regressions early.",
                },
                emit=spy_emit,
            )
            assert saved["source"] == "agent"
            assert saved["status"] == "pending"

            rule_toml = format_rule_toml(rule_from_dict(_schedule_spec("agent-suggested")))
            saved_rule = await record_agent_suggestion(
                app.state.rules_store,
                str(repo),
                {
                    "sentence": "Triage issues on weekdays.",
                    "target": "rule",
                    "draft_content": rule_toml,
                },
                emit=spy_emit,
            )
            assert saved_rule["target"] == "rule"

            for bad_args in (
                {"sentence": f"Remember {ENV_SECRET}", "target": "agents_md"},
                {"sentence": "Valid.", "target": "agents_md", "draft_content": f"- {SECRET_ASSIGN}"},
                {"sentence": "Valid.", "target": "agents_md", "reason": f"Because {ENV_SECRET}"},
            ):
                with pytest.raises(ValueError):
                    await record_agent_suggestion(
                        app.state.rules_store, str(repo), bad_args, emit=spy_emit
                    )

            rows = await app.state.rules_store.list_suggestions(status="pending")
            assert len(rows) == 2
            assert [e["type"] for e in emitted] == [
                "rule_offer_updated",
                "rule_offer_updated",
            ]
            assert not (repo / "AGENTS.md").exists()
            assert not (repo / "CLAUDE.md").exists()
            assert not (repo / ".hypergravity" / "rules").exists()

    asyncio.run(run())


def test_accept_suggestion_protects_existing_rules_and_races(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj_a = make_repo(tmp_path / "proj-a")
    proj_b = make_repo(tmp_path / "proj-b")
    monkeypatch.setattr(keeping, "key_of_this_mac", lambda create=True: secrets.token_bytes(32))
    app = _make_app(tmp_path)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        assert client.portal is not None

        hook_created = client.post(
            "/api/rules",
            json={"project_path": str(proj_b), "spec": _webhook_spec("deploy-hook"), "confirm": True},
        )
        assert hook_created.status_code == 200
        orig_hash = hook_created.json()["current_hash"]
        orig_hook_id = hook_created.json()["hook_id"]
        en = client.post(
            "/api/rules/deploy-hook/enable",
            json={"enabled": True, "expected_hash": orig_hash},
        )
        assert en.status_code == 200

        async def seed_hook() -> None:
            await app.state.rules_store.update_rule_state("deploy-hook", last_cursor="cursor-1")
            assert await app.state.rules_store.record_delivery(orig_hook_id, "deliv-keep")

        client.portal.call(seed_hook)

        sug_a = client.post(
            "/api/rules/suggestions",
            json={
                "source": "agent",
                "project_path": str(proj_a),
                "target": "rule",
                "sentence": "Reuse deploy hook id.",
                "draft_content": "",
            },
        ).json()["suggestion"]
        cross = client.post(
            f"/api/rules/suggestions/{sug_a['id']}/accept",
            json={
                "confirm": True,
                "expected_hash": None,
                "spec": _webhook_spec("deploy-hook"),
                "enable": False,
            },
        )
        assert cross.status_code == 409
        assert cross.json() == {"detail": words.RULE_ALREADY_EXISTS}
        state_b = client.portal.call(app.state.rules_store.get_rule_state, "deploy-hook")
        assert state_b["project_path"] == str(proj_b.resolve())
        assert state_b["enabled"] == 1
        assert state_b["hook_id"] == orig_hook_id
        assert state_b["last_cursor"] == "cursor-1"
        assert not (proj_a / ".hypergravity" / "rules" / "deploy-hook.toml").exists()

        sug_b = client.post(
            "/api/rules/suggestions",
            json={
                "source": "agent",
                "project_path": str(proj_b),
                "target": "rule",
                "sentence": "Raise deploy hook timeout budget.",
                "draft_content": "",
            },
        ).json()["suggestion"]
        widened_hook = _webhook_spec("deploy-hook")
        widened_hook["stop"]["max_minutes"] = 30
        same = client.post(
            f"/api/rules/suggestions/{sug_b['id']}/accept",
            json={
                "confirm": True,
                "expected_hash": orig_hash,
                "spec": widened_hook,
                "enable": False,
            },
        )
        assert same.status_code == 200
        body = same.json()
        assert body["widened"] is True
        assert "webhook_secret" not in body
        assert body["rule"]["enabled"] is False
        assert body["rule"]["paused_reason"] == "file_changed"
        assert body["rule"]["hook_id"] == orig_hook_id
        state_after = client.portal.call(app.state.rules_store.get_rule_state, "deploy-hook")
        assert state_after["last_cursor"] == "cursor-1"
        assert client.portal.call(app.state.rules_store.has_delivery, orig_hook_id, "deliv-keep") is True

        # Accepted suggestion cannot be re-accepted, snoozed, dismissed, or deleted.
        for method, path, payload in (
            ("POST", f"/api/rules/suggestions/{sug_b['id']}/accept", {"confirm": True, "expected_hash": body["sha256"]}),
            ("POST", f"/api/rules/suggestions/{sug_b['id']}/snooze", {"days": 7}),
            ("POST", f"/api/rules/suggestions/{sug_b['id']}/never", None),
            ("DELETE", f"/api/rules/suggestions/{sug_b['id']}", None),
        ):
            res = client.request(method, path, json=payload)
            assert res.status_code == 409, (method, path)


def test_widening_detects_step_reorder_and_removed_ask(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    app = _make_app(tmp_path)
    draft_step = {"id": "draft_fix", "kind": "agent", "effect": "local_copy", "prompt": "Draft fix."}
    ask_step = {"id": "ask_ok", "kind": "ask", "effect": "read_only", "question": "Continue?"}
    gate_step = {"id": "approve_push", "kind": "gate", "effect": "external_once", "action": "push"}
    follow_step = {"id": "follow_up", "kind": "agent", "effect": "local_copy", "prompt": "Follow up."}
    base_spec = _schedule_spec("ordered-rule", steps=[draft_step, ask_step, gate_step, follow_step])

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        created = client.post(
            "/api/rules", json={"project_path": str(repo), "spec": base_spec, "confirm": True}
        )
        assert created.status_code == 200
        h1 = created.json()["current_hash"]
        assert client.post(
            "/api/rules/ordered-rule/enable", json={"enabled": True, "expected_hash": h1}
        ).status_code == 200

        reordered = _schedule_spec("ordered-rule", steps=[draft_step, ask_step, follow_step, gate_step])
        r1 = client.patch(
            "/api/rules/ordered-rule",
            json={"spec": reordered, "expected_hash": h1, "confirm": True},
        )
        assert r1.status_code == 200
        assert r1.json()["widened"] is True
        assert r1.json()["enabled"] is False
        assert r1.json()["paused_reason"] == "file_changed"
        assert r1.json()["enabled_hash"] == h1

        h2 = r1.json()["current_hash"]
        assert client.post(
            "/api/rules/ordered-rule/enable", json={"enabled": True, "expected_hash": h2}
        ).status_code == 200
        no_ask = _schedule_spec("ordered-rule", steps=[draft_step, follow_step, gate_step])
        r2 = client.patch(
            "/api/rules/ordered-rule",
            json={"spec": no_ask, "expected_hash": h2, "confirm": True},
        )
        assert r2.status_code == 200
        assert r2.json()["widened"] is True
        assert r2.json()["enabled"] is False
        assert r2.json()["paused_reason"] == "file_changed"

        h3 = r2.json()["current_hash"]
        assert client.post(
            "/api/rules/ordered-rule/enable", json={"enabled": True, "expected_hash": h3}
        ).status_code == 200
        no_pred = _schedule_spec("ordered-rule", steps=[follow_step, gate_step])
        r3 = client.patch(
            "/api/rules/ordered-rule",
            json={"spec": no_pred, "expected_hash": h3, "confirm": True},
        )
        assert r3.status_code == 200
        assert r3.json()["widened"] is True
        assert r3.json()["enabled"] is False
        assert r3.json()["paused_reason"] == "file_changed"


def test_phone_ws_events_and_decisions_hide_private_projects(tmp_path: Path) -> None:
    known_repo = make_repo(tmp_path / "known")
    private_repo = make_repo(tmp_path / "private")
    listener = free_socket()
    port = listener.getsockname()[1]
    app = _make_app(tmp_path, listener=listener)

    async def run() -> None:
        async with app.router.lifespan_context(app):
            await app.state.db.create_session(
                title="Known", workspace_path=str(known_repo), model_id="default"
            )
            store = app.state.rules_store
            import httpx

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
                base_url="http://mac",
                headers={"Authorization": f"Bearer {app.state.config.token}"},
            ) as mac:
                priv_spec = _schedule_spec(
                    "priv-rule",
                    steps=[{"id": "push_pr", "kind": "gate", "effect": "external_once", "action": "push"}],
                )
                assert (
                    await mac.post(
                        "/api/rules",
                        json={"project_path": str(private_repo), "spec": priv_spec, "confirm": True},
                    )
                ).status_code == 200
                run_row = await store.create_run(
                    owner_kind="rule",
                    owner_id="priv-rule",
                    rule_id="priv-rule",
                    trigger_kind="manual",
                    state="waiting_approval",
                    has_result=True,
                    summary="Private hold",
                )
                payload = {"action": "push", "rule_id": "priv-rule"}
                _, sha = canonical_payload_sha256(payload)
                step_row = await store.begin_step(
                    run_id=str(run_row["run_id"]),
                    owner_kind="rule",
                    owner_id="priv-rule",
                    step_id="push_pr",
                    attempt=1,
                    kind="gate",
                    effect="external_once",
                    state="waiting_approval",
                    payload_sha256=sha,
                )
                await store.update_step(str(step_row["step_run_id"]), result_json={"payload": payload})

                book = app.state.devices
                phone = await DoorPhone.connect(
                    Keys(decode_key(book.public_key), decode_key(book.invite(rights="look"))),
                    port,
                )
                try:
                    phone_dec = await phone.get("/api/decisions")
                    assert phone_dec.status == 200
                    assert phone_dec.json()["items"] == []
                    assert len((await mac.get("/api/decisions")).json()["items"]) == 1

                    ws_stream = await phone.websocket("/ws/events")
                    try:
                        await mac.post(
                            "/api/rules/suggestions",
                            json={
                                "source": "agent",
                                "project_path": str(private_repo),
                                "target": "agents_md",
                                "sentence": "Private secret sentence.",
                                "draft_content": "- Private line.",
                            },
                        )
                        known_res = await mac.post(
                            "/api/rules/suggestions",
                            json={
                                "source": "agent",
                                "project_path": str(known_repo),
                                "target": "agents_md",
                                "sentence": "Known sentence.",
                                "draft_content": "- Known line.",
                            },
                        )
                        known_id = known_res.json()["suggestion"]["id"]
                        event = await asyncio.wait_for(ws_stream.receive_json(), timeout=2.0)
                        assert event == {
                            "type": "rule_offer_updated",
                            "id": known_id,
                            "status": "pending",
                        }
                    finally:
                        ws_stream.close()
                finally:
                    await phone.leave()

    asyncio.run(run())


def test_run_refuses_disabled_and_stopped_rules(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    app = _make_app(tmp_path)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        assert client.portal is not None
        created = client.post(
            "/api/rules",
            json={"project_path": str(repo), "spec": _schedule_spec("stop-rule"), "confirm": True},
        )
        assert created.status_code == 200
        h1 = created.json()["current_hash"]
        assert client.post(
            "/api/rules/stop-rule/enable", json={"enabled": True, "expected_hash": h1}
        ).status_code == 200
        assert client.post(
            "/api/rules/stop-rule/enable", json={"enabled": False}
        ).status_code == 200
        off = client.post("/api/rules/stop-rule/run", json={"confirm": True})
        assert off.status_code == 409

        async def mark_failed() -> None:
            await app.state.rules_store.update_rule_state(
                "stop-rule",
                enabled=False,
                paused_reason="failed_three_times",
                consecutive_failures=3,
            )

        client.portal.call(mark_failed)
        stopped = client.post("/api/rules/stop-rule/run", json={"confirm": True})
        assert stopped.status_code == 409
        assert stopped.json() == {"detail": words.RULE_FAILED_THREE}


def test_never_without_fingerprint_hides_matching_row(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    app = _make_app(tmp_path)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        first = client.post(
            "/api/rules/suggestions",
            json={
                "source": "agent",
                "project_path": str(repo),
                "target": "agents_md",
                "sentence": "Keep functions short.",
                "draft_content": "- Keep functions short.",
            },
        )
        assert first.status_code == 200
        sid = first.json()["suggestion"]["id"]
        nev = client.post(f"/api/rules/suggestions/{sid}/never")
        assert nev.status_code == 200
        assert nev.json()["fingerprint"]

        dup = client.post(
            "/api/rules/suggestions",
            json={
                "source": "agent",
                "project_path": str(repo),
                "target": "agents_md",
                "sentence": "Keep functions short.",
                "draft_content": "- Keep functions short.",
            },
        )
        assert dup.status_code == 200
        assert client.get("/api/rules/suggestions").json()["suggestions"] == []


def test_suggestion_preview_ignores_symlink_claude_md(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("LEAK_ME_SENTINEL\n")
    claude_md = repo / "CLAUDE.md"
    claude_md.write_text("# Safe header\n")
    app = _make_app(tmp_path)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        created = client.post(
            "/api/rules/suggestions",
            json={
                "source": "agent",
                "project_path": str(repo),
                "target": "agents_md",
                "sentence": "Prefer plain output.",
                "draft_content": "- Prefer plain output.",
            },
        )
        assert created.status_code == 200
        claude_md.unlink()
        claude_md.symlink_to(outside)
        listed = client.get("/api/rules/suggestions")
        assert listed.status_code == 200
        raw = json.dumps(listed.json())
        assert "LEAK_ME_SENTINEL" not in raw
        assert listed.json()["suggestions"][0]["current_hash"] is None


def test_runs_scrubs_json_key_context_keys_and_nested_ids(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "proj")
    app = _make_app(tmp_path)

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers["Authorization"] = f"Bearer {KEY}"
        assert client.portal is not None
        created = client.post(
            "/api/rules",
            json={"project_path": str(repo), "spec": _schedule_spec("scrub-rule"), "confirm": True},
        )
        assert created.status_code == 200
        seeded: dict[str, str] = {}

        async def seed_raw() -> None:
            store = app.state.rules_store
            run = await store.create_run(
                owner_kind="rule",
                owner_id="scrub-rule",
                rule_id="scrub-rule",
                trigger_kind="manual",
                state="succeeded",
                has_result=True,
                summary="Done",
            )
            step = await store.begin_step(
                run_id=str(run["run_id"]),
                owner_kind="rule",
                owner_id="scrub-rule",
                step_id="inspect",
                attempt=1,
                kind="agent",
                effect="read_only",
                state="succeeded",
                payload_sha256="a1b2c3d4e5f60718293a4b5c6d7e8f90",
            )
            raw_json = json.dumps(
                {
                    "payload": {"password": "correcthorsebatterystaple"},
                    "api_id": SECRET_ASSIGN.split("=", 1)[1],
                    SECRET_ASSIGN.split("=", 1)[1]: "secret-key-name",
                }
            )
            async with app.state.db._connect() as conn:
                await conn.execute(
                    "UPDATE rule_step_runs SET result_json = ? WHERE step_run_id = ?",
                    (raw_json, str(step["step_run_id"])),
                )
                await conn.commit()
            seeded["run_id"] = str(run["run_id"])
            seeded["step_run_id"] = str(step["step_run_id"])
            seeded["payload_sha256"] = "a1b2c3d4e5f60718293a4b5c6d7e8f90"

        client.portal.call(seed_raw)
        resp = client.get("/api/rules/scrub-rule/runs")
        assert resp.status_code == 200
        raw_out = json.dumps(resp.json())
        assert "correcthorsebatterystaple" not in raw_out
        assert SECRET_ASSIGN.split("=", 1)[1] not in raw_out
        run_out = resp.json()["runs"][0]
        step_out = run_out["steps"][0]
        assert run_out["run_id"] == seeded["run_id"]
        assert step_out["step_run_id"] == seeded["step_run_id"]
        assert step_out["payload_sha256"] == seeded["payload_sha256"]


@pytest.mark.parametrize("remove", [False, True])
def test_waiting_rule_is_visible_in_the_session_list_until_stopped(tmp_path: Path, remove: bool) -> None:
    repo = make_repo(tmp_path / "project")
    spec = _schedule_spec(steps=[
        {"id": "choose", "kind": "ask", "effect": "read_only", "question": "Which colour?"},
    ])
    with TestClient(_make_app(tmp_path), headers={"Authorization": f"Bearer {KEY}"}) as mac:
        rule = mac.post("/api/rules", json={"project_path": str(repo), "spec": spec, "confirm": True})
        assert rule.status_code == 200, rule.text
        path = "/api/rules/triage-issues"
        enabled = mac.post(path + "/enable", json={"enabled": True, "expected_hash": rule.json()["current_hash"]})
        assert enabled.status_code == 200, enabled.text
        ran = mac.post(path + "/run", json={"confirm": True})
        assert ran.status_code == 200, ran.text
        sid = ran.json()["run"]["session_id"]
        assert mac.get("/api/decisions").json()["count"] == 1
        row = next(s for s in mac.get("/api/sessions").json()["sessions"] if s["id"] == sid)
        assert row["work"]["state"] == "needs_you"
        assert row["work"]["why"] == "rule_step"
        assert mac.get("/api/glance").json()["counts"]["needs_you"] == 1
        assert mac.get(f"/api/sessions/{sid}").json()["session"]["work"] == row["work"]
        if remove:
            assert mac.post(path + "/enable", json={"enabled": False}).status_code == 200
            deleted = mac.request("DELETE", path, json={"confirm": True, "remove_file": True})
            assert deleted.status_code == 200 and deleted.json()["removed_file"]
        else:
            assert mac.post("/api/rules/pause-all", json={"paused": True}).status_code == 200
        assert mac.get("/api/decisions").json()["count"] == 0
        assert mac.get("/api/rules").json()["waiting"] == []
        assert mac.get(f"/api/sessions/{sid}").json()["session"]["work"]["why"] != "rule_step"


@pytest.mark.parametrize("external", [False, True])
async def test_agent_proposes_pending_rule_without_changing_files(tmp_path: Path, external: bool):
    from hypergravity_server.agents.turn import AgentTurn
    from hypergravity_server.db import utc_now
    from hypergravity_server.models import ChatMessage, ToolCallItem

    repo = make_repo(tmp_path / "project")
    (repo / ".env").write_text(f"PROJECT_KEY={ENV_SECRET}\n")
    app = _make_app(tmp_path)
    async with app.router.lifespan_context(app):
        agent = app.state.agent
        session = await agent.db.create_session(
            title="Ideas", workspace_path=str(repo), agent_id="claude" if external else "local",
            agent_mode="ask", model_id="default",
        )
        await agent.keeper.created(session)
        await agent.nets.begin(session.id, str(repo))

        async def propose(sentence):
            args = {"sentence": sentence, "target": "agents_md", "draft_content": sentence}
            if external:
                turn = AgentTurn(agent, session, "proposal")
                return await turn.call_proxy_tool("suggest_rule", args)
            call = ToolCallItem(id=secrets.token_hex(6), name="suggest_rule", arguments_json=json.dumps(args))
            msg = ChatMessage(id=secrets.token_hex(6), session_id=session.id, role="assistant",
                              created_at=utc_now(), tool_calls=[call])
            await agent.db.add_message(msg)
            await agent._execute_single_tool_call(
                session_id=session.id, run_id="proposal", assistant_msg=msg, tc=call
            )
            return call.output, call.status != "completed"

        result, failed = await propose("Run checks before merging.")
        assert not failed, result
        assert (await propose(f"Remember {ENV_SECRET}"))[1]
        rows = await app.state.rules_store.list_suggestions(project_path=str(repo.resolve()))
        assert [r["sentence"] for r in rows] == ["Run checks before merging."]
        assert rows[0]["status"] == "pending"
        assert not (repo / "AGENTS.md").exists()
