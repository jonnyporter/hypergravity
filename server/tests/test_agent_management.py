"""Management routes for isolated accounts, custom ACP agents, and custom endpoints."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import stat
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_agents import put_stand_in

from hypergravity_server import agents_api, words
from hypergravity_server.agents import AgentInfo
from hypergravity_server.agents import keychain as keychain_mod
from hypergravity_server.agents import programs
from hypergravity_server.agents import setup as setup_mod
from hypergravity_server.agents.keychain import KEYCHAIN_ENV, KeychainError, KeychainStore
from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.main import create_app
from tests.test_server import MockLMStudioClient

_AUTH = {"Authorization": "Bearer key"}
_LOCAL = ("127.0.0.1", 50000)


def _make_app(tmp_path: Path, db_path: Path | None = None) -> Any:
    config = ServerConfig(token="key", default_workspace=str(tmp_path))
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    return create_app(
        config=config,
        db=Database(db_path or (tmp_path / "test.db")),
        lmstudio=models,
        enable_mdns=False,
        enable_wormhole=False,
    )


def _fake_acp_script(
    log_path: Path,
    *,
    reject_version: bool = True,
    protocol_version: int = 1,
) -> str:
    if reject_version:
        version_block = (
            'if sys.argv[1:] == ["--version"]:\n'
            '    sys.exit("unknown flag --version")\n'
        )
    else:
        version_block = (
            'if sys.argv[1:] == ["--version"]:\n'
            '    print("2.3.4")\n'
            "    sys.exit(0)\n"
        )
    return f"""#!{sys.executable}
import json, os, sys
with open({str(log_path)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
{version_block}for raw in sys.stdin:
    msg = json.loads(raw)
    method = msg.get("method")
    if method == "initialize":
        out = {{"protocolVersion": {protocol_version}, "agentCapabilities": {{}}}}
    elif method == "session/new":
        out = {{
            "sessionId": "custom-1",
            "configOptions": [{{
                "id": "model",
                "currentValue": "m1",
                "options": [{{"value": "m1", "name": "Model 1"}}],
            }}],
        }}
    else:
        out = {{}}
    if "id" in msg:
        sys.stdout.write(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": out}}) + "\\n")
        sys.stdout.flush()
"""


def _patch_httpx_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
    recorded: list[dict[str, Any]],
) -> None:
    real_async_client = httpx.AsyncClient

    def fake_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        # Leave callers with an explicit transport (such as the test's ASGI client) untouched.
        if "transport" in kwargs:
            return real_async_client(*args, **kwargs)
        recorded.append(dict(kwargs))
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(agents_api.httpx, "AsyncClient", fake_async_client)


async def test_accounts_create_list_cancel_signin_and_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(cfg_dir / "config.json"))
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    programs_dir = tmp_path / "programs"
    for binary in ("claude", "codex", "open"):
        put_stand_in(programs_dir / binary)
    (programs_dir / "signed-out-codex").write_text("")

    async def slow_go(program: str, env: dict[str, str], on: setup_mod.Where, show: Any) -> None:
        show("waiting", "https://auth.openai.com/x")
        await asyncio.sleep(60)

    monkeypatch.setitem(
        setup_mod.WAYS, "codex", setup_mod.Way("OpenAI", ("mac", "phone"), slow_go)
    )

    db_path = tmp_path / "test.db"
    app = _make_app(tmp_path, db_path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
        ) as client,
    ):
        # Unsupported or blank accounts are rejected.
        bad_kind = await client.post(
            "/api/agents/accounts",
            json={"kind": "antigravity", "label": "Work"},
            headers=_AUTH,
        )
        assert bad_kind.status_code == 400
        assert bad_kind.json()["detail"] == words.ACCOUNT_UNSUPPORTED

        blank = await client.post(
            "/api/agents/accounts",
            json={"kind": "claude", "label": "   "},
            headers=_AUTH,
        )
        assert blank.status_code == 400

        # Creating a valid account returns 201 and creates a colon-free 0700 folder.
        created = await client.post(
            "/api/agents/accounts",
            json={"kind": "codex", "label": "Work"},
            headers=_AUTH,
        )
        assert created.status_code == 201
        info = created.json()
        account_id = info["id"]
        assert account_id == "codex:work"
        assert info["kind"] == "account"
        assert info["parent_id"] == "codex"
        assert info["label"] == "Work"

        row = await app.state.db.get_agent_account(account_id)
        assert row is not None
        env_dir = Path(row.env_dir)
        assert env_dir.parent == cfg_dir / "accounts"
        assert ":" not in str(env_dir)
        assert stat.S_IMODE(env_dir.stat().st_mode) == 0o700

        # Duplicate label for the same maker returns 409.
        dup = await client.post(
            "/api/agents/accounts",
            json={"kind": "codex", "label": "work"},
            headers=_AUTH,
        )
        assert dup.status_code == 409

        # Wait for initial probe, start sign-in, then confirm DELETE blocks while running.
        catalog = app.state.agent.agents
        await catalog.settled()
        signing_in = await client.post(
            f"/api/agents/{account_id}/sign-in",
            json={"on": "mac"},
            headers=_AUTH,
        )
        assert signing_in.status_code == 200
        assert signing_in.json()["sign_in"]["state"] == "waiting"
        sign_in_task = catalog._sign_ins.task_of(account_id)
        assert sign_in_task is not None and not sign_in_task.done()

        session = await app.state.db.create_session(
            title="Busy",
            workspace_path=str(tmp_path),
            agent_id=account_id,
            model_id="default",
        )
        monkeypatch.setattr(
            app.state.agent,
            "is_running",
            lambda sid: sid == session.id,
        )
        blocked = await client.delete(f"/api/agents/accounts/{account_id}", headers=_AUTH)
        assert blocked.status_code == 409
        assert blocked.json()["detail"] == words.STOP_BEFORE_REMOVE_AGENT
        assert not sign_in_task.done()

        # Once no session runs, DELETE cancels sign-in, removes DB row, and leaves folder on disk.
        monkeypatch.setattr(app.state.agent, "is_running", lambda sid: False)
        deleted = await client.delete(f"/api/agents/accounts/{account_id}", headers=_AUTH)
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "env_dir": str(env_dir)}
        assert sign_in_task.done()
        assert catalog._sign_ins.of(account_id) is None
        assert await app.state.db.get_agent_account(account_id) is None
        assert env_dir.is_dir()

        missing = await client.delete(f"/api/agents/accounts/{account_id}", headers=_AUTH)
        assert missing.status_code == 404

        # Create a second account to confirm persistence across restart.
        second = await client.post(
            "/api/agents/accounts",
            json={"kind": "claude", "label": "Personal"},
            headers=_AUTH,
        )
        assert second.status_code == 201
        second_id = second.json()["id"]
        await catalog.settled()

    restarted = _make_app(tmp_path, db_path)
    async with (
        restarted.router.lifespan_context(restarted),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted, client=_LOCAL),
            base_url="http://mac",
        ) as client,
    ):
        listed = await client.get("/api/agents", headers=_AUTH)
        assert listed.status_code == 200
        assert listed.json()["supports_management"] is True
        ids = {row["id"] for row in listed.json()["agents"]}
        assert second_id in ids
        assert account_id not in ids
    programs.forget_search_path()


async def test_acp_probe_save_persist_and_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()

    good_log = tmp_path / "good.jsonl"
    good_script = tmp_path / "my-acp"
    good_script.write_text(_fake_acp_script(good_log, reject_version=True, protocol_version=1))
    good_script.chmod(0o755)

    bad_log = tmp_path / "bad.jsonl"
    bad_script = tmp_path / "old-acp"
    bad_script.write_text(_fake_acp_script(bad_log, reject_version=False, protocol_version=2))
    bad_script.chmod(0o755)

    non_exec = tmp_path / "not-exec"
    non_exec.write_text("#!/bin/sh\n")
    non_exec.chmod(0o644)

    db_path = tmp_path / "test.db"
    app = _make_app(tmp_path, db_path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
        ) as client,
    ):
        rel = await client.post(
            "/api/agents/acp",
            json={"name": "Rel", "command": "my-acp", "args": ["acp"]},
            headers=_AUTH,
        )
        assert rel.status_code == 400
        assert rel.json()["detail"] == words.ACP_NO_RELATIVE_COMMAND

        not_runnable = await client.post(
            "/api/agents/acp",
            json={"name": "NoExec", "command": str(non_exec), "args": []},
            headers=_AUTH,
        )
        assert not_runnable.status_code == 400
        assert not_runnable.json()["detail"] == words.ACP_NOT_EXECUTABLE

        bad_args = await client.post(
            "/api/agents/acp",
            json={"name": "BadArgs", "command": str(good_script), "args": ["bad\0arg"]},
            headers=_AUTH,
        )
        assert bad_args.status_code == 400
        assert bad_args.json()["detail"] == words.ACP_INVALID_ARGS

        long_args = await client.post(
            "/api/agents/acp",
            json={"name": "LongArgs", "command": str(good_script), "args": ["a" * 1025]},
            headers=_AUTH,
        )
        assert long_args.status_code == 400
        assert long_args.json()["detail"] == words.ACP_INVALID_ARGS

        # Wrong ACP version fails probe and saves nothing.
        rejected = await client.post(
            "/api/agents/acp",
            json={"name": "Old ACP", "command": str(bad_script), "args": ["--stdio"]},
            headers=_AUTH,
        )
        assert rejected.status_code == 409
        assert "ACP version 1" in rejected.json()["detail"]
        assert await app.state.db.list_agent_acp() == []

        # Optional --version failure still succeeds inside a temporary directory and caches ready state.
        created = await client.post(
            "/api/agents/acp",
            json={"name": "My ACP", "command": str(good_script), "args": ["--custom", "--stdio"]},
            headers=_AUTH,
        )
        assert created.status_code == 201
        acp_info = created.json()
        assert acp_info["id"] == "acp:my-acp"
        assert acp_info["kind"] == "acp"
        assert acp_info["state"] == "ready"
        assert acp_info["version"] is None
        assert [m["id"] for m in acp_info["models"]] == ["m1"]

        runs = [json.loads(line) for line in good_log.read_text().splitlines()]
        assert [run["argv"] for run in runs] == [["--version"], ["--custom", "--stdio"]]
        for run in runs:
            cwd = Path(run["cwd"])
            assert cwd.name.startswith("hypergravity-acp-")
            assert not cwd.exists()

        # Immediate GET /api/agents returns the verified ready info without re-running the binary.
        listed = await client.get("/api/agents", headers=_AUTH)
        by_id = {row["id"]: row for row in listed.json()["agents"]}
        assert by_id["acp:my-acp"]["state"] == "ready"
        assert len(good_log.read_text().splitlines()) == 2

    restarted = _make_app(tmp_path, db_path)
    async with (
        restarted.router.lifespan_context(restarted),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted, client=_LOCAL),
            base_url="http://mac",
        ) as client,
    ):
        listed_after = await client.get("/api/agents", headers=_AUTH)
        assert listed_after.status_code == 200
        after_by_id = {row["id"]: row for row in listed_after.json()["agents"]}
        assert after_by_id["acp:my-acp"]["kind"] == "acp"
        assert after_by_id["acp:my-acp"]["name"] == "My ACP"

        dup = await client.post(
            "/api/agents/acp",
            json={"name": "my acp", "command": str(good_script), "args": []},
            headers=_AUTH,
        )
        assert dup.status_code == 409

        # Active session blocks DELETE with 409; stopping allows DELETE.
        session = await restarted.state.db.create_session(
            title="ACP Busy",
            workspace_path=str(tmp_path),
            agent_id="acp:my-acp",
            model_id="m1",
        )
        monkeypatch.setattr(restarted.state.agent, "is_running", lambda sid: sid == session.id)
        blocked = await client.delete("/api/agents/acp/acp:my-acp", headers=_AUTH)
        assert blocked.status_code == 409
        assert blocked.json()["detail"] == words.STOP_BEFORE_REMOVE_AGENT

        monkeypatch.setattr(restarted.state.agent, "is_running", lambda sid: False)
        deleted = await client.delete("/api/agents/acp/acp:my-acp", headers=_AUTH)
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True}
        assert await restarted.state.db.get_agent_acp("acp:my-acp") is None
        assert (await client.delete("/api/agents/acp/acp:my-acp", headers=_AUTH)).status_code == 404
    programs.forget_search_path()


async def test_endpoints_crud_clear_key_no_store_and_scrubbed_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KEYCHAIN_ENV, "memory")
    monkeypatch.setattr(keychain_mod, "_memory_items", {})
    secret = "custom-endpoint-key-987654"
    secret_2 = "replacement-endpoint-key-111222"

    db_path = tmp_path / "test.db"
    app = _make_app(tmp_path, db_path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
        ) as client,
    ):
        # Validation errors never echo secrets.
        bad_proto = await client.post(
            "/api/agents/endpoints",
            json={
                "name": "Bad",
                "protocol": secret,
                "base_url": "https://api.example.com/v1",
                "default_model": "m1",
                "api_key": secret,
            },
            headers=_AUTH,
        )
        assert bad_proto.status_code == 422
        assert secret not in bad_proto.text

        bad_url = await client.post(
            "/api/agents/endpoints",
            json={
                "name": "Bad URL",
                "protocol": "openai",
                "base_url": f"https://user:{secret}@api.example.com/v1",
                "default_model": "m1",
                "api_key": secret,
            },
            headers=_AUTH,
        )
        assert bad_url.status_code == 400
        assert bad_url.headers.get("cache-control") == "no-store"
        assert secret not in bad_url.text

        bad_extra = await client.post(
            "/api/agents/endpoints",
            json={
                "name": "Bad Extra",
                "protocol": "openai",
                "base_url": "https://api.example.com/v1",
                "default_model": "m1",
                "extra_models": ["ok", "bad\nmodel"],
                "api_key": secret,
            },
            headers=_AUTH,
        )
        assert bad_extra.status_code == 400
        assert bad_extra.headers.get("cache-control") == "no-store"
        assert bad_extra.json()["detail"] == words.ENDPOINT_INVALID_EXTRA_MODELS

        non_ascii_key = "sk-café-123456"
        bad_key = await client.post(
            "/api/agents/endpoints",
            json={
                "name": "Non ASCII",
                "protocol": "openai",
                "base_url": "https://api.example.com/v1",
                "default_model": "m1",
                "api_key": non_ascii_key,
            },
            headers=_AUTH,
        )
        assert bad_key.status_code == 400
        assert bad_key.headers.get("cache-control") == "no-store"
        assert bad_key.json()["detail"] == words.ENDPOINT_KEY_INVALID
        assert non_ascii_key not in bad_key.text

        # Create endpoint stores key only in Keychain and returns no-store AgentInfo.
        created = await client.post(
            "/api/agents/endpoints",
            json={
                "name": "OpenRouter",
                "protocol": "openai",
                "base_url": "https://openrouter.ai/api/v1",
                "default_model": "anthropic/claude-sonnet-4",
                "extra_models": ["openai/gpt-5", "anthropic/claude-sonnet-4"],
                "api_key": secret,
            },
            headers=_AUTH,
        )
        assert created.status_code == 201
        assert created.headers.get("cache-control") == "no-store"
        assert secret not in created.text
        ep_info = created.json()
        ep_id = ep_info["id"]
        assert ep_id == "api:openrouter"
        assert ep_info["kind"] == "api"
        assert ep_info["protocol"] == "openai"
        assert ep_info["base_url"] == "https://openrouter.ai/api"
        assert ep_info["has_key"] is True
        assert [m["id"] for m in ep_info["models"]] == ["anthropic/claude-sonnet-4", "openai/gpt-5"]

        saved = await app.state.db.get_agent_endpoint(ep_id)
        assert saved is not None
        store = KeychainStore()
        assert store.get(saved.keychain_ref) == secret

        # Empty api_key on PATCH returns 400 with exact message and leaves saved key untouched.
        empty_key = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"api_key": ""},
            headers=_AUTH,
        )
        assert empty_key.status_code == 400
        assert empty_key.headers.get("cache-control") == "no-store"
        assert empty_key.json()["detail"] == words.ENDPOINT_EMPTY_KEY
        assert store.get(saved.keychain_ref) == secret

        # Omitting api_key keeps saved key while updating other fields.
        patched = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"name": "OpenRouter Main", "extra_models": []},
            headers=_AUTH,
        )
        assert patched.status_code == 200
        assert patched.headers.get("cache-control") == "no-store"
        assert patched.json()["name"] == "OpenRouter Main"
        assert patched.json()["has_key"] is True
        assert [m["id"] for m in patched.json()["models"]] == ["anthropic/claude-sonnet-4"]
        assert store.get(saved.keychain_ref) == secret

        # Conflicting clear_key + api_key returns 400 without mutating Keychain.
        conflict = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"clear_key": True, "api_key": secret_2},
            headers=_AUTH,
        )
        assert conflict.status_code == 400
        assert conflict.headers.get("cache-control") == "no-store"
        assert store.get(saved.keychain_ref) == secret

        # Invalid extra_models and non-ASCII api_key on PATCH return specific 400 messages.
        bad_patch_extra = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"extra_models": ["x" * 201]},
            headers=_AUTH,
        )
        assert bad_patch_extra.status_code == 400
        assert bad_patch_extra.headers.get("cache-control") == "no-store"
        assert bad_patch_extra.json()["detail"] == words.ENDPOINT_INVALID_EXTRA_MODELS

        bad_patch_key = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"api_key": non_ascii_key},
            headers=_AUTH,
        )
        assert bad_patch_key.status_code == 400
        assert bad_patch_key.headers.get("cache-control") == "no-store"
        assert bad_patch_key.json()["detail"] == words.ENDPOINT_KEY_INVALID
        assert non_ascii_key not in bad_patch_key.text
        assert store.get(saved.keychain_ref) == secret

        # Failed clear_key rolls back DB metadata so SQLite and catalog stay in sync.
        real_delete = KeychainStore.delete
        monkeypatch.setattr(
            KeychainStore,
            "delete",
            lambda self, account: (_ for _ in ()).throw(KeychainError("Keychain locked.")),
        )
        failed_clear = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"name": "Should Roll Back", "clear_key": True},
            headers=_AUTH,
        )
        assert failed_clear.status_code == 409
        assert failed_clear.headers.get("cache-control") == "no-store"
        assert (await app.state.db.get_agent_endpoint(ep_id)).name == "OpenRouter Main"
        listed_rollback = {
            row["id"]: row for row in (await client.get("/api/agents", headers=_AUTH)).json()["agents"]
        }
        assert listed_rollback[ep_id]["name"] == "OpenRouter Main"
        assert listed_rollback[ep_id]["has_key"] is True
        assert store.get(saved.keychain_ref) == secret
        monkeypatch.setattr(KeychainStore, "delete", real_delete)

        # Failed Keychain set rolls back DB metadata and leaves old key in place.
        real_set = KeychainStore.set
        monkeypatch.setattr(
            KeychainStore,
            "set",
            lambda self, account, value: (_ for _ in ()).throw(KeychainError("Keychain locked.")),
        )
        failed_set = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"name": "Should Roll Back Key", "api_key": secret_2},
            headers=_AUTH,
        )
        assert failed_set.status_code == 409
        assert (await app.state.db.get_agent_endpoint(ep_id)).name == "OpenRouter Main"
        assert store.get(saved.keychain_ref) == secret
        monkeypatch.setattr(KeychainStore, "set", real_set)

        # Failed DB update never overwrites the saved key in Keychain.
        real_update = app.state.db.update_agent_endpoint

        async def fail_update(*args: Any, **kwargs: Any) -> Any:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(app.state.db, "update_agent_endpoint", fail_update)
        with pytest.raises(sqlite3.OperationalError):
            await client.patch(
                f"/api/agents/endpoints/{ep_id}",
                json={"name": "DB Fails", "api_key": secret_2},
                headers=_AUTH,
            )
        assert store.get(saved.keychain_ref) == secret
        monkeypatch.setattr(app.state.db, "update_agent_endpoint", real_update)

        # Failed clear_key with failed DB rollback still syncs catalog to committed DB row.
        monkeypatch.setattr(
            KeychainStore,
            "delete",
            lambda self, account: (_ for _ in ()).throw(KeychainError("Keychain locked.")),
        )
        calls = {"count": 0}

        async def update_once_then_fail(endpoint_id: str, **kwargs: Any) -> Any:
            calls["count"] += 1
            if calls["count"] == 1:
                return await real_update(endpoint_id, **kwargs)
            raise sqlite3.OperationalError("rollback failed")

        monkeypatch.setattr(app.state.db, "update_agent_endpoint", update_once_then_fail)
        unsynced_clear = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"name": "Committed Name", "clear_key": True},
            headers=_AUTH,
        )
        assert unsynced_clear.status_code == 409
        monkeypatch.setattr(app.state.db, "update_agent_endpoint", real_update)
        monkeypatch.setattr(KeychainStore, "delete", real_delete)
        assert (await app.state.db.get_agent_endpoint(ep_id)).name == "Committed Name"
        synced = {
            row["id"]: row for row in (await client.get("/api/agents", headers=_AUTH)).json()["agents"]
        }
        assert synced[ep_id]["name"] == "Committed Name"
        assert synced[ep_id]["has_key"] is True
        await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"name": "OpenRouter Main"},
            headers=_AUTH,
        )

        # Rotating key updates Keychain without exposing either key.
        rotated = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"api_key": secret_2},
            headers=_AUTH,
        )
        assert rotated.status_code == 200
        assert rotated.headers.get("cache-control") == "no-store"
        assert secret_2 not in rotated.text
        assert rotated.json()["has_key"] is True
        assert store.get(saved.keychain_ref) == secret_2

        # clear_key deletes from Keychain and sets has_key=False.
        cleared = await client.patch(
            f"/api/agents/endpoints/{ep_id}",
            json={"clear_key": True},
            headers=_AUTH,
        )
        assert cleared.status_code == 200
        assert cleared.headers.get("cache-control") == "no-store"
        assert cleared.json()["has_key"] is False
        assert store.has(saved.keychain_ref) is False

        # Re-add key, confirm persistence across restart, then block DELETE while running.
        await client.patch(f"/api/agents/endpoints/{ep_id}", json={"api_key": secret}, headers=_AUTH)

    restarted = _make_app(tmp_path, db_path)
    async with (
        restarted.router.lifespan_context(restarted),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted, client=_LOCAL),
            base_url="http://mac",
        ) as client,
    ):
        listed = await client.get("/api/agents", headers=_AUTH)
        by_id = {row["id"]: row for row in listed.json()["agents"]}
        assert by_id[ep_id]["has_key"] is True
        assert by_id[ep_id]["name"] == "OpenRouter Main"

        session = await restarted.state.db.create_session(
            title="API Busy",
            workspace_path=str(tmp_path),
            agent_id=ep_id,
            model_id="anthropic/claude-sonnet-4",
        )
        monkeypatch.setattr(restarted.state.agent, "is_running", lambda sid: sid == session.id)
        blocked = await client.delete(f"/api/agents/endpoints/{ep_id}", headers=_AUTH)
        assert blocked.status_code == 409
        assert store.has(saved.keychain_ref) is True

        # If Keychain cannot be opened, DELETE returns 409 and leaves DB and catalog intact.
        monkeypatch.setattr(restarted.state.agent, "is_running", lambda sid: False)
        real_ensure = restarted.state.agent.agents._ensure_keychain
        monkeypatch.setattr(restarted.state.agent.agents, "_ensure_keychain", lambda: None)
        no_store_del = await client.delete(f"/api/agents/endpoints/{ep_id}", headers=_AUTH)
        assert no_store_del.status_code == 409
        assert no_store_del.json()["detail"] == words.KEYCHAIN_UNAVAILABLE
        assert await restarted.state.db.get_agent_endpoint(ep_id) is not None
        assert ep_id in {
            row["id"] for row in (await client.get("/api/agents", headers=_AUTH)).json()["agents"]
        }
        assert store.has(saved.keychain_ref) is True
        monkeypatch.setattr(restarted.state.agent.agents, "_ensure_keychain", real_ensure)

        # If Keychain delete fails, DB row stays intact.
        real_delete = KeychainStore.delete
        monkeypatch.setattr(
            KeychainStore,
            "delete",
            lambda self, account: (_ for _ in ()).throw(KeychainError("Keychain locked.")),
        )
        failed_del = await client.delete(f"/api/agents/endpoints/{ep_id}", headers=_AUTH)
        assert failed_del.status_code == 409
        assert await restarted.state.db.get_agent_endpoint(ep_id) is not None

        monkeypatch.setattr(KeychainStore, "delete", real_delete)
        deleted = await client.delete(f"/api/agents/endpoints/{ep_id}", headers=_AUTH)
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True}
        assert await restarted.state.db.get_agent_endpoint(ep_id) is None
        assert store.has(saved.keychain_ref) is False


async def test_endpoint_test_route_headers_redirects_and_scrubbing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(KEYCHAIN_ENV, "memory")
    monkeypatch.setattr(keychain_mod, "_memory_items", {})
    openai_key = "custom-openai-key-abc123"
    anthropic_key = "custom-anthropic-key-xyz789"

    mode = {"case": "openai_ok"}
    client_kwargs: list[dict[str, Any]] = []
    seen_requests: list[httpx.Request] = []

    class _LargeStream(httpx.AsyncByteStream):
        def __init__(self) -> None:
            self.yielded = 0

        async def __aiter__(self) -> AsyncIterator[bytes]:
            chunk = b"x" * (512 * 1024)
            for _ in range(20):
                self.yielded += len(chunk)
                yield chunk

    large_stream = _LargeStream()

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        case = mode["case"]
        if case == "openai_ok":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "gpt-5", "name": "GPT-5"},
                        {"id": "gpt-5\x1b[0m", "name": "Duplicate"},
                        {"id": "\x1b[0m", "name": "Empty"},
                        {"id": f"bad-{openai_key}", "name": "Leak"},
                        {
                            "id": f"bad-{openai_key[:10]}\x1b[0m{openai_key[10:]}",
                            "name": "ANSI Leak",
                        },
                        {"id": "gpt-4o", "name": f"Echo {openai_key}"},
                        {
                            "id": "gpt-4.1",
                            "name": f"Echo {openai_key[:10]}\x1b[0m{openai_key[10:]}",
                        },
                    ]
                },
            )
        if case == "anthropic_ok":
            return httpx.Response(
                200,
                json={"data": [{"id": "claude-sonnet-4", "display_name": "Claude Sonnet 4"}]},
            )
        if case == "redirect":
            return httpx.Response(302, headers={"Location": "https://evil.example/steal"})
        if case == "echo_error":
            return httpx.Response(
                401,
                json={"error": {"message": f"Rejected key {openai_key}"}},
            )
        if case == "echo_ansi_error":
            split = f"{openai_key[:10]}\x1b[0m{openai_key[10:]}"
            return httpx.Response(
                401,
                json={"error": {"message": f"Rejected {split}"}},
            )
        if case == "too_large":
            return httpx.Response(200, stream=large_stream)
        if case == "bad_json":
            return httpx.Response(200, text="<html>not json</html>")
        if case == "timeout":
            raise httpx.ReadTimeout("timed out")
        raise httpx.ConnectError("connection refused")

    _patch_httpx_transport(monkeypatch, handler, client_kwargs)

    app = _make_app(tmp_path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
        ) as client,
    ):
        openai_ep = (
            await client.post(
                "/api/agents/endpoints",
                json={
                    "name": "OpenAI Test",
                    "protocol": "openai",
                    "base_url": "https://api.example.com/proxy/v1",
                    "default_model": "gpt-5",
                    "api_key": openai_key,
                },
                headers=_AUTH,
            )
        ).json()["id"]
        anthropic_ep = (
            await client.post(
                "/api/agents/endpoints",
                json={
                    "name": "Anthropic Test",
                    "protocol": "anthropic",
                    "base_url": "https://anthropic.example.com/v1",
                    "default_model": "claude-sonnet-4",
                    "api_key": anthropic_key,
                },
                headers=_AUTH,
            )
        ).json()["id"]

        ok = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert ok.status_code == 200
        assert ok.headers.get("cache-control") == "no-store"
        assert openai_key not in ok.text
        assert ok.json() == {
            "ok": True,
            "models": [
                {"id": "gpt-5", "name": "GPT-5"},
                {"id": "gpt-4o", "name": "gpt-4o"},
                {"id": "gpt-4.1", "name": "gpt-4.1"},
            ],
            "detail": None,
        }
        assert client_kwargs[-1]["follow_redirects"] is False
        assert client_kwargs[-1]["trust_env"] is False
        assert str(seen_requests[-1].url) == "https://api.example.com/proxy/v1/models"
        assert seen_requests[-1].headers["authorization"] == f"Bearer {openai_key}"

        mode["case"] = "anthropic_ok"
        ok_anth = await client.post(f"/api/agents/endpoints/{anthropic_ep}/test", headers=_AUTH)
        assert ok_anth.status_code == 200
        assert anthropic_key not in ok_anth.text
        assert ok_anth.json() == {
            "ok": True,
            "models": [{"id": "claude-sonnet-4", "name": "Claude Sonnet 4"}],
            "detail": None,
        }
        assert str(seen_requests[-1].url) == "https://anthropic.example.com/v1/models"
        assert seen_requests[-1].headers["x-api-key"] == anthropic_key
        assert seen_requests[-1].headers["anthropic-version"] == "2023-06-01"

        mode["case"] = "redirect"
        redir = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert redir.json() == {
            "ok": False,
            "detail": words.endpoint_test_failed(words.ENDPOINT_REDIRECT_REFUSED),
        }

        mode["case"] = "echo_error"
        err = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert err.headers.get("cache-control") == "no-store"
        assert err.json()["ok"] is False
        assert openai_key not in err.text
        assert "HTTP 401" in err.json()["detail"]

        mode["case"] = "echo_ansi_error"
        ansi_err = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert ansi_err.headers.get("cache-control") == "no-store"
        assert ansi_err.json()["ok"] is False
        assert openai_key not in ansi_err.text
        assert "(hidden: API key)" in ansi_err.json()["detail"]

        mode["case"] = "too_large"
        huge = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert huge.headers.get("cache-control") == "no-store"
        assert huge.json() == {
            "ok": False,
            "detail": words.endpoint_test_failed(words.ENDPOINT_BAD_RESPONSE),
        }
        assert large_stream.yielded < 10 * 1024 * 1024

        # Non-ASCII key stored directly in Keychain returns ok=false instead of HTTP 500.
        saved_openai = await app.state.db.get_agent_endpoint(openai_ep)
        assert saved_openai is not None
        store = KeychainStore()
        bad_stored_key = "sk-café-987654"
        store.set(saved_openai.keychain_ref, bad_stored_key)
        non_ascii_test = await client.post(
            f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH
        )
        assert non_ascii_test.status_code == 200
        assert non_ascii_test.headers.get("cache-control") == "no-store"
        assert bad_stored_key not in non_ascii_test.text
        assert non_ascii_test.json()["ok"] is False
        store.set(saved_openai.keychain_ref, openai_key)

        mode["case"] = "bad_json"
        bad_json = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert bad_json.json() == {
            "ok": False,
            "detail": words.endpoint_test_failed(words.ENDPOINT_BAD_RESPONSE),
        }

        mode["case"] = "timeout"
        timed_out = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert timed_out.json() == {
            "ok": False,
            "detail": words.endpoint_test_failed(words.ENDPOINT_TIMEOUT),
        }

        mode["case"] = "connect"
        down = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert down.json() == {
            "ok": False,
            "detail": words.endpoint_test_failed(words.ENDPOINT_UNREACHABLE),
        }

        await client.patch(
            f"/api/agents/endpoints/{openai_ep}",
            json={"clear_key": True},
            headers=_AUTH,
        )
        no_key = await client.post(f"/api/agents/endpoints/{openai_ep}/test", headers=_AUTH)
        assert no_key.json() == {"ok": False, "detail": words.ENDPOINT_MISSING_KEY}

        assert (await client.post("/api/agents/endpoints/api:missing/test", headers=_AUTH)).status_code == 404


async def test_acp_create_shares_catalog_probe_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/false")
    programs.forget_search_path()
    script = tmp_path / "shared-limit-acp"
    script.write_text("#!/bin/sh\nexit 0\n")
    script.chmod(0o755)

    in_flight = 0
    max_in_flight = 0

    async def slow_check(id: str, place: Any, env: dict[str, str], **kwargs: Any) -> AgentInfo:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.03)
            return AgentInfo(id=id, name=kwargs.get("name") or id, state="ready", kind="acp")
        finally:
            in_flight -= 1

    monkeypatch.setattr(agents_api, "check", slow_check)
    app = _make_app(tmp_path)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=_LOCAL),
            base_url="http://mac",
        ) as client,
    ):
        responses = await asyncio.gather(
            *(
                client.post(
                    "/api/agents/acp",
                    json={"name": f"Agent {idx}", "command": str(script), "args": []},
                    headers=_AUTH,
                )
                for idx in range(6)
            )
        )
        assert [resp.status_code for resp in responses] == [201] * 6
        assert max_in_flight == 4
    programs.forget_search_path()
