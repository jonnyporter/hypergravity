"""Tests for tools registry (`tools.json`), `/api/tools*` routes, and `reset-care`."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from support.programs import private, script_program

from hypergravity_server.config import decode_key, load_or_create_config
from hypergravity_server.main import create_app
from hypergravity_server.mcp_client import McpAuthError, McpError, McpTool, McpToolList, schema_hash
from hypergravity_server.mcp_oauth import OAuthManager, OAuthSignInState, OAuthTokens
from hypergravity_server.mcp_secrets import SecretStoreError
from hypergravity_server.platform import desktop
from hypergravity_server.projects import AllowedTool, Project
from hypergravity_server.tools_store import ToolsStore, _SecretsOAuthStore
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket
from tests.test_server import MockLMStudioClient

PUBLIC_IP = "93.184.216.34"


async def _fake_ip_resolver(host: str, port: int) -> list[str]:
    if host == "rebind.example":
        return ["127.0.0.1"]
    if host in ("127.0.0.1", "localhost", "::1"):
        return ["127.0.0.1"]
    if host.endswith(".local"):
        return ["192.168.1.10"]
    return [PUBLIC_IP]


def _write_skill(root: Path, folder_name: str, *, name: str, description: str, body: str = "Use curl https://example.com") -> Path:
    skill_dir = root / folder_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    scripts = skill_dir / "scripts"
    scripts.mkdir(exist_ok=True)
    (scripts / "check.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    return skill_dir


def _write_fake_stdio_mcp(path: Path) -> Path:
    code = """
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if mid is None:
        continue
    if method == "initialize":
        reply = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake"}}}
    elif method == "tools/list":
        reply = {"jsonrpc": "2.0", "id": mid, "result": {"tools": [{"name": "ping", "description": "Ping server", "inputSchema": {"type": "object"}}]}}
    else:
        reply = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "ok"}]}}
    sys.stdout.write(json.dumps(reply) + "\\n")
    sys.stdout.flush()
"""
    return script_program(path.with_suffix(""), f"#!{sys.executable}\n{code}\n")


class _FakeClient:
    def __init__(self, tools: list[McpTool] | None = None, *, error: Exception | None = None, too_many: bool = False) -> None:
        self.tools = tools or []
        self.error = error
        self.too_many = too_many
        self.closed = False
        self.process_info = None

    async def connect(self) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        return {"protocolVersion": "2025-06-18"}

    async def list_tools(self) -> McpToolList:
        listed = len(self.tools) + (20 if self.too_many else 0)
        return McpToolList(tools=list(self.tools)[:64], too_many_tools=self.too_many or listed > 64, listed_count=listed)

    async def close(self) -> None:
        self.closed = True


def _tool(name: str, desc: str = "List items", *, read_only: bool = False, extra_prop: bool = False) -> McpTool:
    props = {"q": {"type": "string"}} if extra_prop else {}
    schema = {"type": "object", "properties": props}
    return McpTool(
        name=name,
        description=desc,
        input_schema=schema,
        schema_hash=schema_hash(name, desc, schema),
        annotations={"readOnlyHint": read_only},
    )


@asynccontextmanager
async def _running_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, with_phone: bool = True):
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "test.db"))
    config = load_or_create_config()
    config.default_workspace = str(tmp_path)
    listener = free_socket() if with_phone else None
    models = MockLMStudioClient()
    models.base_url = "http://127.0.0.1:9"
    app = create_app(
        config=config,
        network=listener,
        lmstudio=models,
        enable_wormhole=False,
        enable_mdns=False,
    )
    local = ("127.0.0.1", 50000)
    headers = {"Authorization": f"Bearer {config.token}"}
    async with (
        asyncio.timeout(30),
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=local),
            base_url="http://mac",
            headers=headers,
        ) as mac,
    ):
        store: ToolsStore = app.state.tools
        store._ip_resolver = _fake_ip_resolver
        phone = None
        if listener is not None:
            book = app.state.devices
            port = listener.getsockname()[1]
            phone = await DoorPhone.connect(Keys(decode_key(book.public_key), decode_key(book.invite())), port)
        try:
            yield app, store, mac, phone
        finally:
            if phone is not None:
                await phone.leave()


async def _wait_tasks(store: ToolsStore) -> None:
    pending = [*store._connect_tasks.values(), *store._oauth_waiters.values()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def test_web_default_preserves_opt_out_and_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "tools.json"
    store = ToolsStore(path)
    store._load_sync()
    assert store.config.web.enabled
    assert store.config.web.provider == "duckduckgo"
    await store.update_web(fields_set={"enabled"}, enabled=False, is_mac=True)
    reopened = ToolsStore(path)
    reopened._load_sync()
    assert not reopened.config.web.enabled
    path.write_text("{invalid")
    reopened._load_sync()
    assert not reopened.config.web.enabled


async def test_web_settings_ssrf_loopback_and_origin_wipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "web_api_MARKED_SECRET_998877"
    async with _running_app(tmp_path, monkeypatch) as (_, store, mac, phone):
        assert phone is not None
        snap = (await mac.get("/api/tools")).json()
        assert snap["web"] == {
            "enabled": True,
            "provider": "duckduckgo",
            "custom_url": None,
            "has_secret": False,
            "allowed_domains": [],
            "blocked_domains": [],
        }

        res = await mac.post("/api/tools/web/secret", json={"key": secret})
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-store"
        assert res.json() == {"has_secret": True}
        assert secret not in res.text

        # Empty and conflicting secret requests still carry no-store.
        bad_secret = await mac.post("/api/tools/web/secret", json={"key": "", "clear": True})
        assert bad_secret.status_code == 400
        assert bad_secret.headers["cache-control"] == "no-store"

        # Phone may toggle web and set remote HTTPS custom URL, keeping secret across same origin.
        patched = await phone.request("PATCH", "/api/tools/web", json={
            "enabled": True,
            "provider": "custom",
            "custom_url": "https://search.example.com/v1",
            "allowed_domains": ["*.Docs.RS.", "docs.rs"],
        })
        assert patched.status == 200
        assert patched.json()["allowed_domains"] == ["docs.rs"]
        assert patched.json()["has_secret"] is True

        same_origin = await phone.request("PATCH", "/api/tools/web", json={
            "custom_url": "https://search.example.com/v2",
        })
        assert same_origin.status == 200
        assert same_origin.json()["has_secret"] is True

        # Phone rejected on loopback; Mac allowed; SSRF rejected for both.
        for bad_loop in ("http://127.0.0.1:8080/search", "https://localhost:8080/search", "http://[::1]:8080/search"):
            assert (await phone.request("PATCH", "/api/tools/web", json={"custom_url": bad_loop})).status == 403
        for ssrf in (
            "http://search.example.com/v1",
            "https://10.0.0.5/search",
            "https://192.168.1.2/search",
            "https://169.254.169.254/latest",
            "https://printer.local/search",
            "https://rebind.example/search",
            "https://user:pass@search.example.com/search",
        ):
            assert (await mac.patch("/api/tools/web", json={"custom_url": ssrf})).status_code == 400

        # Origin change wipes web secret; tools.json stays 0600 and never stores secrets.
        moved = await mac.patch("/api/tools/web", json={"custom_url": "https://other.example.com/v1"})
        assert moved.status_code == 200
        assert moved.json()["has_secret"] is False
        assert secret not in store.path.read_text(encoding="utf-8")
        assert private(store.path, 0o600)

        # Mac can configure loopback custom search URL.
        mac_loop = await mac.patch("/api/tools/web", json={"custom_url": "http://127.0.0.1:8080/search"})
        assert mac_loop.status_code == 200

        # Clearing secret via POST works with no-store.
        assert (await mac.post("/api/tools/web/secret", json={"key": secret})).json() == {"has_secret": True}
        cleared = await mac.post("/api/tools/web/secret", json={"clear": True})
        assert cleared.status_code == 200
        assert cleared.headers["cache-control"] == "no-store"
        assert cleared.json() == {"has_secret": False}


async def test_server_phone_guards_risky_env_and_secret_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    header_secret = "lin_api_MARKED_HDR_0123456789"
    env_secret = "env_api_MARKED_ENV_0123456789"
    async with _running_app(tmp_path, monkeypatch) as (_, store, mac, phone):
        assert phone is not None
        store._client_factory = lambda server, secrets: _FakeClient(
            error=McpError(f"boom {header_secret} sk_live_UNLEARNED1234567890")
        )

        # Phone cannot add stdio, env_keys, command, args, auth_kind=env, or loopback URL.
        for payload in (
            {"name": "Local", "transport": "stdio", "command": "/bin/echo"},
            {"name": "Env", "transport": "http", "url": "https://mcp.example.com/mcp", "env_keys": ["API_KEY"]},
            {"name": "EnvEmpty", "transport": "http", "url": "https://mcp.example.com/mcp", "env_keys": []},
            {"name": "Cmd", "transport": "http", "url": "https://mcp.example.com/mcp", "command": "ls"},
            {"name": "Args", "transport": "http", "url": "https://mcp.example.com/mcp", "args": ["-a"]},
            {"name": "EnvAuth", "transport": "http", "url": "https://mcp.example.com/mcp", "auth_kind": "env"},
            {"name": "Loop", "transport": "http", "url": "http://127.0.0.1:8080/mcp"},
            {"name": "Loop6", "transport": "http", "url": "http://[::1]:8080/mcp"},
        ):
            reply = await phone.request("POST", "/api/tools/servers", json=payload)
            assert reply.status == 403, payload

        # Phone can add remote HTTPS server and save header secret.
        created = await phone.request("POST", "/api/tools/servers", json={
            "name": "Linear",
            "transport": "http",
            "url": "https://mcp.linear.app/mcp",
            "header_name": "Authorization",
            "auth_kind": "header",
        })
        assert created.status == 201
        srv_id = created.json()["id"]
        await _wait_tasks(store)

        saved = await phone.request("POST", f"/api/tools/servers/{srv_id}/secret", json={
            "header": "Authorization",
            "value": f"Bearer {header_secret}",
        })
        assert saved.status == 200
        assert saved.headers["cache-control"] == "no-store"
        assert saved.json() == {"has_secret": True, "secret_names": ["Authorization"]}
        assert header_secret not in saved.body.decode("utf-8")

        # Header injection and hop-by-hop headers are rejected with no-store.
        bad_hdr = await mac.post(f"/api/tools/servers/{srv_id}/secret", json={
            "header": "Host",
            "value": "evil.example",
        })
        assert bad_hdr.status_code == 400
        assert bad_hdr.headers["cache-control"] == "no-store"
        bad_val = await mac.post(f"/api/tools/servers/{srv_id}/secret", json={
            "header": "X-Token",
            "value": "abc\r\nX-Injected: 1",
        })
        assert bad_val.status_code == 400
        assert bad_val.headers["cache-control"] == "no-store"

        # Retry triggers error containing learned and heuristic secrets; both are redacted.
        retried = await mac.post(f"/api/tools/servers/{srv_id}/retry")
        assert retried.status_code == 200
        body = retried.json()
        assert body["state"] == "failed"
        assert header_secret not in (body["last_error"] or "")
        assert "UNLEARNED1234567890" not in (body["last_error"] or "")

        snap_text = (await mac.get("/api/tools")).text
        detail_text = (await mac.get(f"/api/tools/servers/{srv_id}")).text
        assert header_secret not in snap_text and header_secret not in detail_text
        assert "UNLEARNED1234567890" not in snap_text and "UNLEARNED1234567890" not in detail_text

        # RedactingFilter is installed on MCP loggers.
        mcp_log = logging.getLogger("hypergravity_server.mcp_client")
        rec = logging.LogRecord("hypergravity_server.mcp_client", logging.ERROR, "", 0, f"leak {header_secret}", (), None)
        assert all(f.filter(rec) for f in mcp_log.filters)
        assert header_secret not in rec.getMessage()

        # Phone cannot save env secrets or patch command/args/env_keys/loopback URL.
        assert (await phone.request("POST", f"/api/tools/servers/{srv_id}/secret", json={"env": {"TOK": "val"}})).status == 403
        assert (await phone.request("PATCH", f"/api/tools/servers/{srv_id}", json={"url": "http://127.0.0.1:9000/mcp"})).status == 403
        assert (await phone.request("PATCH", f"/api/tools/servers/{srv_id}", json={"command": "/bin/sh"})).status == 403
        assert (await phone.request("PATCH", f"/api/tools/servers/{srv_id}", json={"args": ["-c"]})).status == 403
        assert (await phone.request("PATCH", f"/api/tools/servers/{srv_id}", json={"env_keys": ["A"]})).status == 403
        assert (await phone.request("PATCH", f"/api/tools/servers/{srv_id}", json={"transport": "stdio"})).status == 403

        # Mac rejects risky env_keys on create/patch and risky env vars on /secret.
        for risky in ("PATH", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES", "NODE_OPTIONS", "HYPERGRAVITY_KEEP_KEY"):
            res = await mac.post("/api/tools/servers", json={
                "name": "Bad", "transport": "stdio", "command": "/bin/echo", "env_keys": [risky],
            })
            assert res.status_code == 400, risky

        stdio = await mac.post("/api/tools/servers", json={
            "name": "LocalTool", "transport": "stdio", "command": "/bin/echo", "env_keys": ["MY_TOKEN"], "enabled": False,
        })
        assert stdio.status_code == 201
        stdio_id = stdio.json()["id"]
        assert (await mac.patch(f"/api/tools/servers/{stdio_id}", json={"env_keys": ["LD_PRELOAD"]})).status_code == 400
        risky_secret = await mac.post(f"/api/tools/servers/{stdio_id}/secret", json={"env": {"PATH": "/tmp"}})
        assert risky_secret.status_code == 400
        assert risky_secret.headers["cache-control"] == "no-store"

        ok_env = await mac.post(f"/api/tools/servers/{stdio_id}/secret", json={"env": {"MY_TOKEN": env_secret}})
        assert ok_env.status_code == 200
        assert ok_env.headers["cache-control"] == "no-store"
        assert env_secret not in ok_env.text
        assert env_secret not in store.path.read_text(encoding="utf-8")


async def test_origin_change_trust_reset_schema_change_and_stdio_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first_tool = _tool("list_issues", read_only=True)
    changed_tool = _tool("list_issues", read_only=True, extra_prop=True)
    blocked_tool = _tool("delete_issue")
    client_state = {"tools": [first_tool, blocked_tool], "too_many": False}

    async with _running_app(tmp_path, monkeypatch, with_phone=False) as (app, store, mac, _):
        store._client_factory = lambda server, secrets: _FakeClient(
            tools=client_state["tools"], too_many=client_state["too_many"]
        )
        created = await mac.post("/api/tools/servers", json={
            "name": "Linear",
            "transport": "http",
            "url": "https://mcp.linear.app/v1",
            "header_name": "Authorization",
            "auth_kind": "header",
        })
        assert created.status_code == 201
        srv_id = created.json()["id"]
        await _wait_tasks(store)

        await mac.post(f"/api/tools/servers/{srv_id}/secret", json={"header": "Authorization", "value": "Bearer tok_secret_12345"})
        retried = (await mac.post(f"/api/tools/servers/{srv_id}/retry")).json()
        assert retried["state"] == "ready"
        assert retried["tool_count"] == 2
        assert retried["line"] == "Ready, 2 tools, global"

        # Allow one tool, block the other; record matching grant on a project.
        patched = (await mac.patch(f"/api/tools/servers/{srv_id}", json={
            "tool_policies": {"list_issues": {"mode": "allow"}, "delete_issue": {"mode": "blocked"}},
        })).json()
        modes = {t["name"]: t["mode"] for t in patched["tools"]}
        assert modes == {"list_issues": "allow", "delete_issue": "blocked"}

        await app.state.projects.update(
            str(tmp_path),
            lambda p: Project(**{
                **p.model_dump(),
                "always_allowed_tools": [
                    AllowedTool(server_id=srv_id, tool_name="list_issues", schema_hash=first_tool.schema_hash)
                ],
            }),
        )

        # Schema change resets allow to ask with schema_changed=True, keeps blocked.
        client_state["tools"] = [changed_tool, blocked_tool]
        refreshed = (await mac.post(f"/api/tools/servers/{srv_id}/retry")).json()
        by_name = {t["name"]: t for t in refreshed["tools"]}
        assert by_name["list_issues"]["mode"] == "ask"
        assert by_name["list_issues"]["schema_changed"] is True
        assert by_name["delete_issue"]["mode"] == "blocked"
        assert refreshed["schema_changed_count"] == 1

        # Re-allow clears schema_changed; origin change wipes secrets and resets trust even if PATCH re-allows.
        reallowed = (await mac.patch(f"/api/tools/servers/{srv_id}", json={
            "tool_policies": {"list_issues": {"mode": "allow"}},
        })).json()
        assert next(t for t in reallowed["tools"] if t["name"] == "list_issues")["schema_changed"] is False

        moved = (await mac.patch(f"/api/tools/servers/{srv_id}", json={
            "url": "https://other.example.com/v1",
            "tool_policies": {"list_issues": {"mode": "allow"}},
        })).json()
        await _wait_tasks(store)
        assert moved["has_secret"] is False
        moved_tool = next(t for t in moved["tools"] if t["name"] == "list_issues")
        assert moved_tool["mode"] == "ask"
        assert moved_tool["schema_changed"] is True
        assert app.state.projects.of(str(tmp_path)).always_allowed_tools == []

        # Too-many-tools surfaces state="too_many_tools".
        client_state["too_many"] = True
        many = (await mac.post(f"/api/tools/servers/{srv_id}/retry")).json()
        assert many["state"] == "too_many_tools"
        assert many["too_many_tools"] is True

        # Delete removes server, secrets, and config entry.
        assert (await mac.delete(f"/api/tools/servers/{srv_id}")).json() == {"deleted": True}
        assert (await mac.get(f"/api/tools/servers/{srv_id}")).status_code == 404

        # Real fake stdio server starts, reports pid, and stops cleanly with enabled=False.
        store._client_factory = None
        script = _write_fake_stdio_mcp(tmp_path / "fake_mcp.py")
        stdio = (await mac.post("/api/tools/servers", json={
            "name": "FakeStdio",
            "transport": "stdio",
            "command": str(script),
            "env_keys": ["API_KEY"],
        })).json()
        stdio_id = stdio["id"]
        await _wait_tasks(store)
        detail = (await mac.get(f"/api/tools/servers/{stdio_id}")).json()
        assert detail["state"] == "ready"
        assert detail["process"]["pid"] is not None

        await mac.post(f"/api/tools/servers/{stdio_id}/secret", json={"env": {"API_KEY": "stdio_secret_123456"}})
        stopped = (await mac.post(f"/api/tools/servers/{stdio_id}/stop")).json()
        assert stopped["enabled"] is False
        assert stopped["state"] == "stopped"
        assert stopped["process"] is None
        assert stopped["has_secret"] is True

        # Changing stdio command wipes env secrets.
        changed = (await mac.patch(f"/api/tools/servers/{stdio_id}", json={"args": ["--v2"]})).json()
        assert changed["has_secret"] is False

        # Persistence survives a fresh ToolsStore reading tools.json.
        reloaded = ToolsStore(path=store.path, secrets_store=store.secrets)
        await reloaded.start()
        assert [s.id for s in reloaded.config.servers] == [stdio_id]
        await reloaded.close()


async def test_oauth_skills_and_reset_care(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened_urls: list[str] = []

    async def fake_open(url: str) -> bool:
        opened_urls.append(url)
        return True

    def oauth_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(200, json={
                "resource": "https://oauth.example.com/mcp",
                "authorization_servers": ["https://auth.example.com"],
            })
        if request.url.path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={
                "issuer": "https://auth.example.com",
                "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "https://auth.example.com/token",
                "registration_endpoint": "https://auth.example.com/register",
                "code_challenge_methods_supported": ["S256"],
            })
        if request.url.path == "/register":
            return httpx.Response(201, json={"client_id": "dyn-client-1"})
        return httpx.Response(404)

    async with _running_app(tmp_path, monkeypatch) as (app, store, mac, phone):
        assert phone is not None
        old_oauth = store._oauth
        store._oauth = OAuthManager(
            _SecretsOAuthStore(store.secrets),
            open_url=fake_open,
            resolver=store._mcp_resolver(),
            transport=httpx.MockTransport(oauth_handler),
            scrubber=store.scrub_error,
        )
        await old_oauth.close()
        store._client_factory = lambda server, secrets: _FakeClient(error=McpAuthError("Sign-in needed.", status_code=401))

        created = (await mac.post("/api/tools/servers", json={
            "name": "OAuthSrv",
            "transport": "http",
            "url": "https://oauth.example.com/mcp",
            "auth_kind": "oauth",
        })).json()
        srv_id = created["id"]
        await _wait_tasks(store)
        assert (await mac.get(f"/api/tools/servers/{srv_id}")).json()["state"] == "sign_in_needed"

        # OAuth sign-in is Mac-only.
        assert (await phone.request("POST", f"/api/tools/servers/{srv_id}/sign-in")).status == 403
        assert (await phone.request("DELETE", f"/api/tools/servers/{srv_id}/sign-in")).status == 403

        started = await mac.post(f"/api/tools/servers/{srv_id}/sign-in")
        assert started.status_code == 200
        assert started.headers["cache-control"] == "no-store"
        assert started.json()["state"] == "waiting"
        assert started.json()["on"] == "mac"
        assert opened_urls

        cancelled = (await mac.delete(f"/api/tools/servers/{srv_id}/sign-in")).json()
        assert cancelled["sign_in"] is None
        assert cancelled["state"] == "sign_in_needed"

        # Skills: add folder, inspect, patch, reveal (mocked open -R), forget without deleting files.
        skills_root = tmp_path / "custom-skills"
        skill_dir = _write_skill(skills_root, "api-review", name="api-review", description="Checks API changes")
        assert (await phone.request("POST", "/api/tools/skill-folders", json={"path": str(skills_root)})).status == 403
        assert (await mac.post("/api/tools/skill-folders", json={"path": str(skills_root)})).json() == {"looking": True}

        snap = (await mac.get("/api/tools")).json()
        matched = [s for s in snap["skills"] if s["name"] == "api-review"]
        assert len(matched) == 1
        sk_id = matched[0]["id"]

        detail = (await mac.get(f"/api/tools/skills/{sk_id}")).json()
        assert detail["scripts"] == ["scripts/check.sh"]
        assert "network" in detail["cues"]
        assert detail["size_bytes"] > 0

        patched = (await phone.request("PATCH", f"/api/tools/skills/{sk_id}", json={"enabled": False, "is_hidden": True})).json()
        assert patched["enabled"] is False
        assert patched["is_hidden"] is True

        seen_open: list[tuple[Any, ...]] = []

        class _Proc:
            async def wait(self) -> int:
                return 0

        async def _fake_exec(*args: Any, **kwargs: Any) -> _Proc:
            seen_open.append(args)
            return _Proc()

        with monkeypatch.context() as mp:
            mp.setattr(asyncio, "create_subprocess_exec", _fake_exec)
            if sys.platform != "darwin":
                mp.setattr(desktop, "show_in_folder", lambda path: seen_open.append(("/usr/bin/open", "-R", path)))
            assert (await phone.request("POST", f"/api/tools/skills/{sk_id}/reveal")).status == 403
            assert (await mac.post(f"/api/tools/skills/{sk_id}/reveal")).json() == {"status": "shown"}
        assert seen_open == [("/usr/bin/open", "-R", os.path.realpath(str(skill_dir)))]

        assert (await phone.request("DELETE", "/api/tools/skill-folders", json={"path": str(skills_root)})).status == 403
        assert (await mac.request("DELETE", "/api/tools/skill-folders", json={"path": str(skills_root)})).json() == {"looking": True}
        assert (skill_dir / "SKILL.md").is_file()

        other_proj = tmp_path / "unregistered"
        other_proj.mkdir()
        assert (await phone.get(f"/api/tools?project={other_proj}")).status == 403
        assert (await mac.get(f"/api/tools?project={other_proj}")).status_code == 200

        # reset-care clears outside_read taint on the session.
        session = await app.state.db.create_session(
            title="Web task",
            workspace_path=str(tmp_path),
            agent_id="claude",
            model_id="default",
        )
        await app.state.work.created(session)
        assert await app.state.work.taint(session.id, "docs.rs")
        tainted_work = app.state.work.work_for(session)
        assert tainted_work.outside_read == ["docs.rs"]

        reset = await phone.request("POST", f"/api/sessions/{session.id}/reset-care")
        assert reset.status == 200
        assert reset.json()["outside_read"] == []
        assert (await mac.post("/api/sessions/missing/reset-care")).status_code == 404


async def test_corrupt_tools_json_is_not_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools_path = tmp_path / "tools.json"
    tools_path.write_text("{broken json", encoding="utf-8")
    async with _running_app(tmp_path, monkeypatch, with_phone=False) as (_, _, mac, _):
        assert (await mac.get("/api/tools")).status_code == 200
        res = await mac.patch("/api/tools/web", json={"enabled": True})
        assert res.status_code == 409
        assert tools_path.read_text(encoding="utf-8") == "{broken json"


async def test_secret_wipe_failures_rollback_and_delete_saves_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _running_app(tmp_path, monkeypatch, with_phone=False) as (app, store, mac, _):
        # Web origin change leaves old URL and API key untouched when clear_web_key fails.
        await mac.post("/api/tools/web/secret", json={"key": "web_key_stay_12345"})
        await mac.patch("/api/tools/web", json={
            "enabled": True, "provider": "custom", "custom_url": "https://search.example.com/v1"
        })
        def _fail_clear() -> bool:
            raise SecretStoreError("Secrets folder is locked.")

        with monkeypatch.context() as mp:
            mp.setattr(store.secrets, "clear_web_key", _fail_clear)
            failed_web = await mac.patch("/api/tools/web", json={"custom_url": "https://other.example.com/v1"})
        assert failed_web.status_code == 409
        assert store.config.web.custom_url == "https://search.example.com/v1"
        assert store.secrets.has_web_key() is True
        saved_disk = json.loads(store.path.read_text(encoding="utf-8"))
        assert saved_disk["web"]["custom_url"] == "https://search.example.com/v1"

        # Server origin change leaves old URL, secrets, and allowed tools untouched when wipe fails.
        tool = _tool("list_issues")
        store._client_factory = lambda server, secrets: _FakeClient(tools=[tool])
        srv_id = (await mac.post("/api/tools/servers", json={
            "name": "Linear", "transport": "http", "url": "https://mcp.linear.app/v1", "auth_kind": "header",
        })).json()["id"]
        await _wait_tasks(store)
        await mac.post(f"/api/tools/servers/{srv_id}/secret", json={"header": "Authorization", "value": "Bearer lin_secret_12345"})
        await mac.post(f"/api/tools/servers/{srv_id}/retry")
        live_before_move = store._clients[srv_id]
        await mac.patch(f"/api/tools/servers/{srv_id}", json={"tool_policies": {"list_issues": {"mode": "allow"}}})
        await app.state.projects.update(
            str(tmp_path),
            lambda p: Project(**{
                **p.model_dump(),
                "always_allowed_tools": [
                    AllowedTool(server_id=srv_id, tool_name="list_issues", schema_hash=tool.schema_hash)
                ],
            }),
        )

        def _fail_delete(_sid: str) -> bool:
            raise SecretStoreError("Secrets folder is locked.")

        with monkeypatch.context() as mp:
            mp.setattr(store.secrets, "delete_server_secrets", _fail_delete)
            failed_move = await mac.patch(f"/api/tools/servers/{srv_id}", json={"url": "https://other.example.com/v1"})
        assert failed_move.status_code == 409
        assert store._server(srv_id).url == "https://mcp.linear.app/v1"
        assert store.secrets.has_server_secret(srv_id) is True
        assert app.state.projects.of(str(tmp_path)).always_allowed_tools
        assert live_before_move.closed is False

        # delete_server does not close client or delete secrets when _save() fails.
        live_fake = store._clients[srv_id]

        def _fail_save() -> None:
            raise OSError("disk full")

        with monkeypatch.context() as mp:
            mp.setattr(store, "_save", _fail_save)
            with pytest.raises(OSError, match="disk full"):
                await store.delete_server(srv_id)
        assert store._server(srv_id).id == srv_id
        assert live_fake.closed is False
        assert store.secrets.has_server_secret(srv_id) is True


async def test_concurrent_updates_preserve_trust_resets_and_wipe_stale_origins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool_v1 = _tool("list_issues")
    tool_v2 = _tool("list_issues", extra_prop=True)
    tool_new = _tool("create_issue")
    client_state = {"tools": [tool_v1]}

    async with _running_app(tmp_path, monkeypatch, with_phone=False) as (app, store, mac, _):
        store._client_factory = lambda server, secrets: _FakeClient(tools=client_state["tools"])
        srv_id = (await mac.post("/api/tools/servers", json={
            "name": "Linear", "transport": "http", "url": "https://a.example/mcp",
        })).json()["id"]
        await _wait_tasks(store)
        await mac.patch(f"/api/tools/servers/{srv_id}", json={"tool_policies": {"list_issues": {"mode": "allow"}}})

        entered = asyncio.Event()
        release = asyncio.Event()
        orig_validate = store._validate_url

        async def _gated_validate(raw_url: str, *, is_mac: bool, for_mcp: bool) -> str:
            if raw_url == "https://a.example/v2":
                entered.set()
                await release.wait()
            return await orig_validate(raw_url, is_mac=is_mac, for_mcp=for_mcp)

        monkeypatch.setattr(store, "_validate_url", _gated_validate)
        patch_task = asyncio.create_task(
            mac.patch(f"/api/tools/servers/{srv_id}", json={"url": "https://a.example/v2", "name": "Linear Prod"})
        )
        await entered.wait()
        # Concurrent refresh sees schema change on list_issues and adds create_issue.
        client_state["tools"] = [tool_v2, tool_new]
        await mac.post(f"/api/tools/servers/{srv_id}/retry")
        release.set()
        res = await patch_task
        assert res.status_code == 200
        by_name = {t["name"]: t for t in res.json()["tools"]}
        assert by_name["list_issues"]["mode"] == "ask"
        assert by_name["list_issues"]["schema_changed"] is True
        assert "create_issue" in by_name

        # Stale PATCH back to a.example while b.example owns a secret must wipe b.example's secret.
        entered_stale = asyncio.Event()
        release_stale = asyncio.Event()

        async def _gated_stale(raw_url: str, *, is_mac: bool, for_mcp: bool) -> str:
            if raw_url == "https://a.example/v3":
                entered_stale.set()
                await release_stale.wait()
            return await orig_validate(raw_url, is_mac=is_mac, for_mcp=for_mcp)

        monkeypatch.setattr(store, "_validate_url", _gated_stale)
        stale_task = asyncio.create_task(
            mac.patch(f"/api/tools/servers/{srv_id}", json={"url": "https://a.example/v3"})
        )
        await entered_stale.wait()
        await mac.patch(f"/api/tools/servers/{srv_id}", json={"url": "https://b.example/mcp"})
        await mac.post(f"/api/tools/servers/{srv_id}/secret", json={"header": "Authorization", "value": "Bearer b_secret_12345"})
        release_stale.set()
        moved_back = (await stale_task).json()
        assert moved_back["url"] == "https://a.example/v3"
        assert moved_back["has_secret"] is False

        # Concurrent web PATCH preserves allowed_domains and wipes secret when switching back to stale origin.
        web_entered = asyncio.Event()
        web_release = asyncio.Event()
        await mac.patch("/api/tools/web", json={"custom_url": "https://w1.example/search"})

        async def _gated_web(raw_url: str, *, is_mac: bool, for_mcp: bool) -> str:
            if raw_url == "https://w1.example/v2":
                web_entered.set()
                await web_release.wait()
            return await orig_validate(raw_url, is_mac=is_mac, for_mcp=for_mcp)

        monkeypatch.setattr(store, "_validate_url", _gated_web)
        web_task = asyncio.create_task(mac.patch("/api/tools/web", json={"custom_url": "https://w1.example/v2"}))
        await web_entered.wait()
        await mac.patch("/api/tools/web", json={"custom_url": "https://w2.example/search", "allowed_domains": ["docs.rs"]})
        await mac.post("/api/tools/web/secret", json={"key": "w2_secret_12345"})
        web_release.set()
        web_res = (await web_task).json()
        assert web_res["allowed_domains"] == ["docs.rs"]
        assert web_res["has_secret"] is False


async def test_sign_in_failure_with_old_tokens_and_races(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    connect_calls = 0

    class _FakeOAuth:
        def __init__(self) -> None:
            self.states: dict[str, OAuthSignInState] = {}
            self.tokens: dict[str, OAuthTokens] = {}
            self.cancelled: list[str] = []
            self.started = asyncio.Event()
            self.release_start = asyncio.Event()
            self.gate_start = False
            self.finish_event = asyncio.Event()
            self.next_finish_state: OAuthSignInState = OAuthSignInState(state="failed", line="Sign-in timed out.")

        def state_of(self, server_id: str) -> OAuthSignInState | None:
            return self.states.get(server_id)

        async def start(self, server_id: str, *_args: Any, **_kwargs: Any) -> OAuthSignInState:
            self.started.set()
            if self.gate_start:
                await self.release_start.wait()
            view = OAuthSignInState(state="waiting", link="https://auth.example/go", line="Finish signing in.")
            self.states[server_id] = view
            return view

        async def wait(self, server_id: str) -> OAuthTokens | None:
            await self.finish_event.wait()
            self.states[server_id] = self.next_finish_state
            return self.tokens.get(server_id)

        async def cancel(self, server_id: str) -> None:
            self.cancelled.append(server_id)
            self.states.pop(server_id, None)

        async def delete_server(self, server_id: str) -> None:
            self.cancelled.append(server_id)
            self.states.pop(server_id, None)
            self.tokens.pop(server_id, None)

        async def close(self) -> None:
            return None

    async with _running_app(tmp_path, monkeypatch, with_phone=False) as (_, store, mac, _):
        old_oauth = store._oauth
        fake_oauth = _FakeOAuth()
        store._oauth = fake_oauth  # type: ignore[assignment]
        await old_oauth.close()

        def _make_client(server: Any, secrets: dict[str, Any]) -> _FakeClient:
            nonlocal connect_calls
            connect_calls += 1
            return _FakeClient()

        store._client_factory = _make_client
        srv_id = (await mac.post("/api/tools/servers", json={
            "name": "OAuthSrv", "transport": "http", "url": "https://oauth.example/mcp", "auth_kind": "oauth", "enabled": False,
        })).json()["id"]

        # Stored dead token must not mask a failed browser sign-in.
        fake_oauth.tokens[srv_id] = OAuthTokens(access_token="expired_token_12345")
        started = await mac.post(f"/api/tools/servers/{srv_id}/sign-in")
        assert started.status_code == 200
        fake_oauth.finish_event.set()
        await _wait_tasks(store)
        detail = (await mac.get(f"/api/tools/servers/{srv_id}")).json()
        assert detail["enabled"] is False
        assert connect_calls == 0
        assert store._runtime[srv_id].state == "failed"
        assert store._runtime[srv_id].last_error == "Sign-in timed out."

        # Racing stop during oauth.start() cancels the new flow and returns 409 without clobbering stopped state.
        fake_oauth.gate_start = True
        fake_oauth.started.clear()
        fake_oauth.release_start.clear()
        sign_in_task = asyncio.create_task(mac.post(f"/api/tools/servers/{srv_id}/sign-in"))
        await fake_oauth.started.wait()
        stopped = (await mac.post(f"/api/tools/servers/{srv_id}/stop")).json()
        assert stopped["state"] == "stopped"
        fake_oauth.release_start.set()
        raced = await sign_in_task
        assert raced.status_code == 409
        assert (await mac.get(f"/api/tools/servers/{srv_id}")).json()["state"] == "stopped"
        assert srv_id not in store._oauth_waiters

        # Racing delete during oauth.start() cancels the new flow and returns 404 without leaking runtime state.
        fake_oauth.started.clear()
        fake_oauth.release_start.clear()
        del_sign_in_task = asyncio.create_task(mac.post(f"/api/tools/servers/{srv_id}/sign-in"))
        await fake_oauth.started.wait()
        assert (await mac.delete(f"/api/tools/servers/{srv_id}")).status_code == 200
        fake_oauth.release_start.set()
        raced_del = await del_sign_in_task
        assert raced_del.status_code == 404
        assert srv_id not in store._runtime
        assert srv_id not in store._oauth_waiters


async def test_secret_422_no_echo_live_client_state_refresh_400_prune_and_threads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    loop_thread = threading.get_ident()
    secret_threads: list[int] = []
    tool_v1 = _tool("list_issues")
    tool_v2 = _tool("list_issues", extra_prop=True)
    client_holder: dict[str, Any] = {}

    class _StatefulClient(_FakeClient):
        def __init__(self, tools: list[McpTool], *, error: Exception | None = None) -> None:
            super().__init__(tools=tools, error=error)
            self.state = "ready"
            self.last_error: str | None = None

    async with _running_app(tmp_path, monkeypatch, with_phone=False) as (app, store, mac, _):
        # Record thread IDs for McpSecrets calls.
        orig_set_web = store.secrets.set_web_key
        orig_get_srv = store.secrets.get_server_secrets

        def _wrapped_set_web(value: str) -> None:
            secret_threads.append(threading.get_ident())
            orig_set_web(value)

        def _wrapped_get_srv(server_id: str) -> dict[str, Any] | None:
            secret_threads.append(threading.get_ident())
            return orig_get_srv(server_id)

        monkeypatch.setattr(store.secrets, "set_web_key", _wrapped_set_web)
        monkeypatch.setattr(store.secrets, "get_server_secrets", _wrapped_get_srv)

        # Secret 422 errors never echo submitted secrets and always include Cache-Control: no-store.
        long_secret = "SECRET_ECHO_GUARD_" + ("s" * 16385)
        web_422 = await mac.post("/api/tools/web/secret", json={"key": long_secret})
        assert web_422.status_code == 422
        assert web_422.headers["cache-control"] == "no-store"
        assert "SECRET_ECHO_GUARD_" not in web_422.text
        assert "input" not in web_422.json()

        bad_json = await mac.post("/api/tools/web/secret", content=b"{not json", headers={"content-type": "application/json"})
        assert bad_json.status_code == 422
        assert bad_json.headers["cache-control"] == "no-store"

        missing_404 = await mac.get("/api/tools/servers/missing")
        assert missing_404.status_code == 404
        assert missing_404.headers["cache-control"] == "no-store"

        await mac.post("/api/tools/web/secret", json={"key": "thread_check_secret_12345"})

        def _make_stateful(server: Any, secrets: dict[str, Any]) -> _StatefulClient:
            client = client_holder.get("next") or _StatefulClient([tool_v1])
            client_holder["current"] = client
            return client

        store._client_factory = _make_stateful
        srv_id = (await mac.post("/api/tools/servers", json={
            "name": "Linear", "transport": "http", "url": "https://oauth.example/mcp", "auth_kind": "oauth",
        })).json()["id"]
        await _wait_tasks(store)

        srv_422_val = await mac.post(f"/api/tools/servers/{srv_id}/secret", json={"header": "Authorization", "value": long_secret})
        assert srv_422_val.status_code == 422
        assert srv_422_val.headers["cache-control"] == "no-store"
        assert "SECRET_ECHO_GUARD_" not in srv_422_val.text

        srv_422_env = await mac.post(f"/api/tools/servers/{srv_id}/secret", json={"env": "RAW_ENV_SECRET_12345"})
        assert srv_422_env.status_code == 422
        assert srv_422_env.headers["cache-control"] == "no-store"
        assert "RAW_ENV_SECRET_12345" not in srv_422_env.text

        # Live client crash and idle stop are reflected immediately with redacted last_error.
        live = client_holder["current"]
        live.state = "failed"
        live.last_error = "crashed with sk_live_CRASHED1234567890"
        crashed = (await mac.get(f"/api/tools/servers/{srv_id}")).json()
        assert crashed["state"] == "failed"
        assert "CRASHED1234567890" not in (crashed["last_error"] or "")
        assert (await mac.get("/api/tools")).json()["servers"][0]["state"] == "failed"

        live.state = "stopped"
        assert (await mac.get(f"/api/tools/servers/{srv_id}")).json()["state"] == "stopped"

        # Schema change on retry prunes Project.always_allowed_tools even when tools.json mode was "ask".
        await app.state.projects.update(
            str(tmp_path),
            lambda p: Project(**{
                **p.model_dump(),
                "always_allowed_tools": [
                    AllowedTool(server_id=srv_id, tool_name="list_issues", schema_hash=tool_v1.schema_hash)
                ],
            }),
        )
        client_holder["next"] = _StatefulClient([tool_v2])
        await mac.post(f"/api/tools/servers/{srv_id}/retry")
        assert app.state.projects.of(str(tmp_path)).always_allowed_tools == []

        # OAuth refresh failure (HTTP 400 invalid_grant) reports sign_in_needed instead of failed.
        old_oauth = store._oauth
        monkeypatch.setattr(
            old_oauth,
            "state_of",
            lambda sid: OAuthSignInState(state="failed", line="Sign-in needed.") if sid == srv_id else None,
        )
        client_holder["next"] = _StatefulClient([], error=McpAuthError("Sign-in expired: invalid_grant.", status_code=400))
        refreshed = (await mac.post(f"/api/tools/servers/{srv_id}/retry")).json()
        assert refreshed["state"] == "sign_in_needed"

        # McpSecrets calls ran off the asyncio event loop thread.
        assert secret_threads and all(tid != loop_thread for tid in secret_threads)
