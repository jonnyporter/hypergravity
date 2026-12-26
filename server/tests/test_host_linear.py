"""Linear MCP tracker adapter: PKCE OAuth, scrubbing, issue link, taint, and PR link-back."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import socket
import time
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from hypergravity_server import host_keys
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import get_global_values, set_global_source
from hypergravity_server.hosts import (
    ADAPTERS,
    HostAuthError,
    HostNotFound,
    HostNotSupported,
    HostProblem,
    PullRequestDetail,
    host_for_kind,
)
from hypergravity_server.hosts.linear import ADAPTER, LINEAR_MCP_URL, LinearHost, LinearOAuthStore
from hypergravity_server.mcp_client import McpError
from hypergravity_server.mcp_oauth import OAuthTokens
from tests.test_workers_api import _make_app

_ACCESS = "lin-oauth-access-secret-1"
_REFRESH = "lin-oauth-refresh-secret-1"
_ROTATED_ACCESS = "lin-oauth-access-secret-2"
_ROTATED_REFRESH = "lin-oauth-refresh-secret-2"
_OPAQUE_CURSOR = "eyJpZCI6IjEyMzQ1Njc4OTAifQ=="
_UUID = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"


def _public_resolver(host: str, port: int) -> list[tuple[Any, ...]]:
    del host
    return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", port))]


async def _raw_get(url: str) -> str:
    parsed = urlsplit(url)
    port = parsed.port or 80
    target = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        request = f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
        writer.write(request.encode("ascii"))
        await writer.drain()
        data = await reader.read()
    finally:
        writer.close()
        await writer.wait_closed()
    return data.decode("utf-8", errors="replace")


def _patch_keychain(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, str], Mock]:
    saved: dict[str, str] = {}
    store = Mock(set=saved.__setitem__, get=saved.get, delete=lambda key: saved.pop(key, None) is not None)
    fresh_values = Values()
    fresh_keys = host_keys.HostKeys()
    monkeypatch.setattr(host_keys, "STORE", store)
    monkeypatch.setattr(host_keys, "VALUES", fresh_values)
    monkeypatch.setattr(host_keys, "keys", fresh_keys)
    monkeypatch.setattr("hypergravity_server.host_api.keys", fresh_keys)
    monkeypatch.setattr("hypergravity_server.main.host_keys", fresh_keys)
    return saved, store


def _make_oauth_transport(
    *,
    seen_token_forms: list[dict[str, str]] | None = None,
    token_reply: dict[str, Any] | None = None,
    token_status: int = 200,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(
                200,
                json={
                    "resource": LINEAR_MCP_URL,
                    "authorization_servers": ["https://auth.linear.app"],
                    "scopes_supported": ["read", "write"],
                },
            )
        if request.method == "GET" and path == "/.well-known/oauth-authorization-server":
            return httpx.Response(
                200,
                json={
                    "issuer": "https://auth.linear.app",
                    "authorization_endpoint": "https://auth.linear.app/authorize",
                    "token_endpoint": "https://auth.linear.app/token",
                    "registration_endpoint": "https://auth.linear.app/register",
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        if request.method == "POST" and path == "/register":
            return httpx.Response(201, json={"client_id": "hg-linear-client"})
        if request.method == "POST" and path == "/token":
            parsed = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()}
            if seen_token_forms is not None:
                seen_token_forms.append(parsed)
            if token_status >= 400:
                return httpx.Response(token_status, json={"error": "invalid_grant"})
            body = token_reply or {
                "access_token": _ACCESS,
                "refresh_token": _REFRESH,
                "token_type": "Bearer",
                "expires_in": 3600,
            }
            return httpx.Response(200, json=body)
        return httpx.Response(404, json={"error": "not_found"})

    return httpx.MockTransport(handler)


def _seed_tokens(
    *,
    access_token: str = _ACCESS,
    refresh_token: str | None = _REFRESH,
    expires_at: float | None = None,
    url: str = LINEAR_MCP_URL,
    account: str | None = None,
) -> None:
    tokens = OAuthTokens(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at if expires_at is not None else time.time() + 3600,
        client_id="hg-linear-client",
        authorization_server="https://auth.linear.app",
        token_endpoint="https://auth.linear.app/token",
        resource=LINEAR_MCP_URL,
    )
    LinearOAuthStore(url, account).save("linear", tokens)


def _rpc_json(req_id: Any, payload: Any, *, is_error: bool = False) -> httpx.Response:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return httpx.Response(
        200,
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": text}], "isError": is_error},
        },
    )


def _make_mcp_transport(
    tools: list[dict[str, Any]],
    on_call: Any,
    *,
    seen_auth: list[str] | None = None,
    fail_once_401: bool = False,
    always_status: int | None = None,
    on_first_401: Any = None,
) -> httpx.MockTransport:
    state = {"failed_401": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            return httpx.Response(204)
        auth = request.headers.get("authorization", "")
        if seen_auth is not None:
            seen_auth.append(auth)
        if always_status is not None:
            return httpx.Response(always_status, json={"error": "denied"})
        if fail_once_401 and not state["failed_401"]:
            state["failed_401"] = True
            if on_first_401 is not None:
                on_first_401()
            return httpx.Response(
                401,
                headers={"WWW-Authenticate": 'Bearer resource_metadata="https://mcp.linear.app/.well-known/oauth-protected-resource/mcp"'},
                json={"error": "unauthorized"},
            )
        msg = json.loads(request.content.decode("utf-8"))
        method = msg.get("method")
        req_id = msg.get("id")
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "sess-linear-1"},
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "serverInfo": {"name": "linear"},
                    },
                },
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}})
        if method == "tools/call":
            params = msg.get("params") or {}
            reply, is_error = on_call(params.get("name"), params.get("arguments") or {})
            return _rpc_json(req_id, reply, is_error=is_error)
        return httpx.Response(400, json={"error": "unexpected"})

    return httpx.MockTransport(handler)


async def test_registry_discovery_and_pure_tracker() -> None:
    assert ADAPTER is ADAPTERS["linear"]
    assert ADAPTER.id == "linear"
    assert ADAPTER.name == "Linear"
    assert ADAPTER.priority == 40
    assert ADAPTER.supports_issues is True
    assert ADAPTER.supports_pull_requests is False
    assert ADAPTER.auth_kind == "oauth"
    with pytest.raises(KeyError):
        host_for_kind("linear")  # type: ignore[arg-type]
    for remote in (
        "git@github.com:org/repo.git",
        "git@gitlab.com:group/repo.git",
        "https://codeberg.org/org/repo.git",
        "https://linear.app/team/issue/LIN-1",
    ):
        assert not ADAPTER.matches_remote(remote)

    bound = ADAPTER.for_project(LINEAR_MCP_URL, "LIN")
    assert bound is not ADAPTER
    assert bound._project == "LIN"
    assert ADAPTER._project is None

    for bad_url in (
        "http://mcp.linear.app/mcp",
        "https://user:pass@mcp.linear.app/mcp",
        "https://mcp.linear.app/mcp?token=abc",
        "https://mcp.linear.app/mcp#frag",
    ):
        with pytest.raises(HostProblem):
            ADAPTER.for_project(bad_url, "LIN")
    for bad_team in ("../etc", "-flag", "bad team"):
        with pytest.raises(HostProblem):
            ADAPTER.for_project(LINEAR_MCP_URL, bad_team)

    detail = PullRequestDetail(number=1, url="https://github.com/org/repo/pull/1")
    for call in (
        ADAPTER.view_request(".", 1),
        ADAPTER.check_logs(".", detail),
        ADAPTER.list_requests("."),
        ADAPTER.merge_request(".", 1),
        ADAPTER.set_ready(".", 1),
        ADAPTER.close_request(".", 1),
        ADAPTER.reopen_request(".", 1),
        ADAPTER.set_auto_merge(".", 1, True),
        ADAPTER.reply_to_thread(".", 1, "t1", "ok"),
        ADAPTER.set_reviewers(".", 1, ["alice"]),
        ADAPTER.update_base(".", 1, "main"),
        ADAPTER.publish_repo(".", "repo"),
    ):
        with pytest.raises(HostNotSupported):
            await call


async def test_pkce_oauth_flow_origin_wipe_and_keychain_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert host_keys.STORE.service == "net.oovra.hypergravity.hosts"
    saved, store = _patch_keychain(monkeypatch)
    other = Values()
    other.remember("OTHER", "a-test-webhook-secret")
    set_global_source("test_other", other)

    opened_urls: list[str] = []
    token_forms: list[dict[str, str]] = []

    async def fake_open(url: str) -> bool:
        opened_urls.append(url)
        return True

    linear = LinearHost(
        oauth_transport=_make_oauth_transport(seen_token_forms=token_forms),
        resolver=_public_resolver,
        open_url=fake_open,
    )
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    try:
        state = await linear.sign_in()
        assert state.state == "waiting" and state.link
        assert opened_urls == [state.link]
        query = parse_qs(urlsplit(state.link).query)
        assert query["code_challenge_method"] == ["S256"]
        assert query["resource"] == [LINEAR_MCP_URL]
        redirect_uri = query["redirect_uri"][0]
        oauth_state = query["state"][0]
        challenge = query["code_challenge"][0]

        bad_reply = await _raw_get(f"{redirect_uri}?code=code-1&state=wrong-state")
        assert bad_reply.startswith("HTTP/1.1 400")
        ok_reply = await _raw_get(f"{redirect_uri}?code=code-1&state={oauth_state}")
        assert ok_reply.startswith("HTTP/1.1 200")

        tokens = await linear.finish_sign_in()
        assert tokens is not None
        assert tokens.access_token == _ACCESS
        assert len(token_forms) == 1
        verifier = token_forms[0]["code_verifier"]
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        assert expected == challenge
        assert token_forms[0]["resource"] == LINEAR_MCP_URL

        status = await linear.status(str(tmp_path))
        assert status.kind is None and status.cli is None and status.installed and status.signed_in
        assert "linear" in saved
        assert LinearOAuthStore("https://other.example.com/mcp").load("linear") is None
        assert LinearOAuthStore(LINEAR_MCP_URL, "other").load("linear") is None

        # Deleting from a different origin or account must leave the stored entry untouched.
        LinearOAuthStore("https://other.example.com/mcp").delete("linear")
        LinearOAuthStore(LINEAR_MCP_URL, "other").delete("linear")
        assert "linear" in saved

        global_values = get_global_values()
        assert global_values is not None
        redacted = global_values.out_of(f"{_ACCESS} {_REFRESH} a-test-webhook-secret")
        assert all(secret not in redacted for secret in (_ACCESS, _REFRESH, "a-test-webhook-secret"))

        host_keys.keys.load()
        assert host_keys.keys.token("linear", LINEAR_MCP_URL, None) == _ACCESS
        assert host_keys.keys.token("linear", "https://other.example.com/mcp", None) is None

        with TestClient(app, headers=headers) as mac:
            hosts_resp = mac.get("/api/hosts")
            assert hosts_resp.status_code == 200
            entry = next(h for h in hosts_resp.json()["hosts"] if h["id"] == "linear")
            assert entry["auth_kind"] == "oauth"
            assert entry["supports_issues"] and not entry["supports_pull_requests"]
            assert entry["has_token"] is True
            assert _ACCESS not in hosts_resp.text and _REFRESH not in hosts_resp.text

            binding = {
                "host_kind": "github",
                "tracker_kind": "linear",
                "tracker_project": "LIN",
                "tracker_url": LINEAR_MCP_URL,
            }
            assert mac.patch("/api/project", params={"path": str(tmp_path)}, json=binding).status_code == 200
            changed = mac.patch(
                "/api/project",
                params={"path": str(tmp_path)},
                json={"tracker_url": "https://other.example.com/mcp"},
            )
            assert changed.status_code == 200 and not saved
        assert _ACCESS.encode() not in (tmp_path / "test.db").read_bytes()

        # Marker write failure prevents saving an orphaned Keychain item.
        with monkeypatch.context() as mp:
            mp.setattr(
                "hypergravity_server.hosts.linear._write_private_file",
                Mock(side_effect=OSError("disk full")),
            )
            with pytest.raises(McpError, match=host_keys.LOCKED):
                LinearOAuthStore(LINEAR_MCP_URL).save("linear", tokens)
        assert not saved and "linear" not in host_keys.keys._saved

        # Locked Keychain on save never leaks secret text.
        saved, store = _patch_keychain(monkeypatch)
        store.set = Mock(side_effect=host_keys.KeychainError(_ACCESS))
        with pytest.raises(McpError) as exc:
            LinearOAuthStore(LINEAR_MCP_URL).save("linear", tokens)
        assert _ACCESS not in str(exc.value)

        # Locked Keychain on load surfaces LOCKED rather than signed-out.
        store.get = Mock(side_effect=host_keys.KeychainError(_ACCESS))
        with pytest.raises(HostProblem, match=host_keys.LOCKED):
            await linear.status(str(tmp_path))
        assert "linear" in host_keys.keys.unavailable
        with pytest.raises(HostProblem, match=host_keys.LOCKED):
            await linear.list_issues(str(tmp_path))

        # Failing marker unlink after delete still clears in-memory _saved.
        store.get = saved.get
        store.set = saved.__setitem__
        store.delete = lambda key: saved.pop(key, None) is not None
        _seed_tokens()
        with monkeypatch.context() as mp:
            mp.setattr(Path, "unlink", Mock(side_effect=OSError("busy")))
            LinearOAuthStore(LINEAR_MCP_URL).delete("linear")
        assert not saved and "linear" not in host_keys.keys._saved
    finally:
        set_global_source("test_other", None)
        set_global_source("hosts_trackers", None)


async def test_token_refresh_and_unauthorized_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved, _ = _patch_keychain(monkeypatch)
    tools = [{"name": "list_issues", "inputSchema": {"type": "object", "properties": {}}}]
    seen_auth: list[str] = []
    token_forms: list[dict[str, str]] = []
    try:
        # Missing token fails before any network call.
        unauth = LinearHost(
            transport=_make_mcp_transport(tools, lambda *_: ({"issues": []}, False), seen_auth=seen_auth),
            oauth_transport=_make_oauth_transport(seen_token_forms=token_forms),
            resolver=_public_resolver,
        )
        with pytest.raises(HostAuthError):
            await unauth.list_issues(str(tmp_path))
        assert not seen_auth

        # Expired token refreshes before hitting the MCP endpoint.
        _seed_tokens(expires_at=time.time() - 60)
        refreshed = LinearHost(
            transport=_make_mcp_transport(tools, lambda *_: ({"issues": []}, False), seen_auth=seen_auth),
            oauth_transport=_make_oauth_transport(
                seen_token_forms=token_forms,
                token_reply={
                    "access_token": _ROTATED_ACCESS,
                    "refresh_token": _ROTATED_REFRESH,
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            ),
            resolver=_public_resolver,
        )
        page = await refreshed.list_issues(str(tmp_path))
        assert page.tracker == "linear" and page.issues == []
        assert token_forms[0]["grant_type"] == "refresh_token"
        assert f"Bearer {_ROTATED_ACCESS}" in seen_auth
        global_values = get_global_values()
        assert global_values is not None
        assert _ROTATED_REFRESH not in global_values.out_of(_ROTATED_REFRESH)

        # Closing a pending sign-in manager while 401 retry runs must not raise RuntimeError.
        seen_auth.clear()
        _seed_tokens(access_token=_ACCESS, refresh_token=_REFRESH)
        pending_manager = Mock()

        async def _noop_close() -> None:
            return None

        pending_manager.close = _noop_close
        closed_pending: list[bool] = []
        retrying = LinearHost(
            transport=_make_mcp_transport(
                tools,
                lambda *_: ({"issues": []}, False),
                seen_auth=seen_auth,
                fail_once_401=True,
                on_first_401=lambda: closed_pending.append(bool(retrying._managers.pop("", None))),
            ),
            oauth_transport=_make_oauth_transport(
                token_reply={
                    "access_token": _ROTATED_ACCESS,
                    "refresh_token": _ROTATED_REFRESH,
                    "token_type": "Bearer",
                    "expires_in": 3600,
                }
            ),
            resolver=_public_resolver,
        )
        retrying._managers[""] = pending_manager
        await retrying.list_issues(str(tmp_path))
        assert closed_pending == [True]
        assert seen_auth[0] == f"Bearer {_ACCESS}"
        assert f"Bearer {_ROTATED_ACCESS}" in seen_auth

        # Persistent 403 surfaces HostAuthError.
        forbidden = LinearHost(
            transport=_make_mcp_transport(tools, lambda *_: ({}, False), always_status=403),
            oauth_transport=_make_oauth_transport(),
            resolver=_public_resolver,
        )
        with pytest.raises(HostAuthError):
            await forbidden.list_issues(str(tmp_path))

        await retrying.sign_out()
        assert not saved
        assert not (await retrying.status(str(tmp_path))).signed_in
    finally:
        set_global_source("hosts_trackers", None)


async def test_sign_in_race_and_non_mcp_error_cleanup() -> None:
    started_first = asyncio.Event()
    release_first = asyncio.Event()
    created: list[Mock] = []

    def make_fake_manager(idx: int) -> Mock:
        mgr = Mock()
        mgr.closed = False

        async def close() -> None:
            mgr.closed = True

        async def start(*args: Any, **kwargs: Any) -> Any:
            del args, kwargs
            if idx == 1:
                started_first.set()
                await release_first.wait()
                raise McpError("old flow failed")
            if idx == 2:
                return Mock(state="waiting")
            raise OSError("port unavailable")

        mgr.close = close
        mgr.start = start
        return mgr

    linear = LinearHost()

    def factory(account: str | None) -> Mock:
        del account
        mgr = make_fake_manager(len(created) + 1)
        created.append(mgr)
        return mgr

    linear._make_manager = factory  # type: ignore[method-assign]
    task1 = asyncio.create_task(linear.sign_in())
    await started_first.wait()
    await linear.sign_in()
    assert linear._managers[""] is created[1]
    assert created[0].closed

    release_first.set()
    with pytest.raises(HostProblem, match="old flow failed"):
        await task1
    # Failed older flow must not evict the newer sign-in manager.
    assert linear._managers[""] is created[1]

    with pytest.raises(OSError, match="port unavailable"):
        await linear.sign_in()
    assert "" not in linear._managers
    assert created[2].closed


async def test_issues_crud_scrubbing_link_pr_and_taint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_keychain(monkeypatch)
    _seed_tokens()
    (tmp_path / ".env").write_text("API_KEY=my-test-linear-env-key\n")
    other = Values()
    other.remember("WEBHOOK", "my-global-webhook-secret")
    set_global_source("test_other", other)

    calls: list[tuple[str, dict[str, Any]]] = []
    tools = [
        {"name": "list_issues", "inputSchema": {"type": "object", "properties": {"team": {}, "query": {}, "limit": {}, "cursor": {}}}},
        {"name": "save_issue", "inputSchema": {"type": "object", "properties": {"id": {}, "team": {}, "title": {}, "description": {}, "labels": {}, "state": {}}}},
        {"name": "save_comment", "inputSchema": {"type": "object", "properties": {"issueId": {}, "body": {}}}},
    ]

    def on_call(name: str, args: dict[str, Any]) -> tuple[Any, bool]:
        calls.append((name, args))
        if name == "list_issues":
            if "cursor" not in args:
                return {
                    "issues": [
                        {
                            "identifier": "LIN-42",
                            "title": "<b>Fix</b>\u200b\u202e backoff",
                            "description": (
                                "<p>&amp;lt;script&amp;gt;alert(1)&amp;lt;/script&amp;gt;</p> "
                                "<scr<script>x</script>ipt>alert(2)</script> "
                                "my-test-linear-env-key my-global-webhook-secret "
                                "<style>alert(3)"
                            ),
                            "state": {"name": "In Progress", "type": "started"},
                            "labels": ["retry"],
                            "url": "https://x:pass@linear.app/team/issue/LIN-42",
                            "creator": {"displayName": "Sam"},
                        },
                        {
                            "identifier": "LIN-43",
                            "title": "Old done item",
                            "state": {"name": "Done", "type": "completed"},
                            "url": "https://linear.app/team/issue/LIN-43",
                        },
                    ],
                    "pageInfo": {"hasNextPage": True, "endCursor": _OPAQUE_CURSOR},
                }, False
            assert args["cursor"] == _OPAQUE_CURSOR
            return {
                "issues": [
                    {
                        "identifier": "LIN-44",
                        "title": "Cursor page issue",
                        "state": {"name": "Todo", "type": "unstarted"},
                        "labels": {"nodes": [{"name": "bug"}]},
                        "url": "https://linear.app/team/issue/LIN-44",
                    }
                ],
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }, False
        if name == "save_issue":
            return {
                "identifier": args.get("id") or "LIN-45",
                "title": args.get("title") or "Fix backoff",
                "state": {"name": args.get("state") or "Todo"},
                "labels": args.get("labels") or [],
                "url": f"https://linear.app/team/issue/{args.get('id') or 'LIN-45'}",
            }, False
        if name == "save_comment":
            return "Comment created", False
        return "unknown tool", True

    linear = LinearHost(
        transport=_make_mcp_transport(tools, on_call),
        oauth_transport=_make_oauth_transport(),
        resolver=_public_resolver,
    )
    monkeypatch.setitem(ADAPTERS, "linear", linear)
    app, cfg = _make_app(tmp_path)
    try:
        with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}) as mac:
            path = "/api/project/issues"
            project = {"path": str(tmp_path), "tracker": "linear"}
            open_resp = mac.get(path, params=project | {"state": "open"})
            assert open_resp.status_code == 200, open_resp.text
            body = open_resp.json()
            assert body["tracker"] == "linear" and body["has_more"] is False
            assert [item["number"] for item in body["issues"]] == ["LIN-42", "LIN-44"]
            assert body["issues"][0]["title"] == "Fix backoff"
            assert body["issues"][0]["url"] == ""
            assert body["issues"][1]["labels"] == ["bug"]
            for forbidden in (
                "<b>", "<script>", "<style>", "alert(1)", "alert(2)", "alert(3)",
                "\u200b", "\u202e", "my-test-linear-env-key", "my-global-webhook-secret", "pass@",
            ):
                assert forbidden not in open_resp.text

            closed_resp = mac.get(path, params=project | {"state": "closed"})
            assert [item["number"] for item in closed_resp.json()["issues"]] == ["LIN-43"]
            all_resp = mac.get(path, params=project | {"state": "all"})
            assert [item["number"] for item in all_resp.json()["issues"]] == ["LIN-42", "LIN-43", "LIN-44"]

            assert mac.post(path, json=project | {"title": "No team"}).status_code == 409
            assert mac.patch("/api/project", params={"path": str(tmp_path)}, json={
                "host_kind": "github", "tracker_kind": "linear", "tracker_project": "LIN",
            }).status_code == 200
            assert not ADAPTER._project

            created = mac.post(path, json={"path": str(tmp_path), "title": "New task", "body": "Details", "labels": ["api"]})
            assert created.status_code == 200, created.text
            assert created.json()["number"] == "LIN-45"
            assert ("save_issue", {"team": "LIN", "title": "New task", "description": "Details", "labels": ["api"]}) in calls
            assert mac.post(path, json={"path": str(tmp_path), "title": "my-test-linear-env-key"}).status_code == 409

            updated = mac.patch(path + "/LIN-42", json={"path": str(tmp_path), "state": "closed", "labels": ["done"]})
            assert updated.status_code == 200, updated.text
            assert ("save_issue", {"id": "LIN-42", "state": "Done", "labels": ["done"]}) in calls

            assert not [c for c in calls if c[0] == "save_comment"]
            session = mac.post("/api/sessions", json={
                "workspace_path": str(tmp_path), "tracker": "linear", "issue_number": "LIN-42", "model_id": "local",
            })
            assert session.status_code == 200, session.text
            assert "Linear issue #LIN-42" in app.state.work.tainted_by(session.json()["id"])
            assert not [c for c in calls if c[0] == "save_comment"]

            pr_url = "https://github.com/org/repo/pull/5"
            for bad in (pr_url + "?token=abc", pr_url.replace("https", "http"), "https://a:b@github.com/org/repo/pull/5"):
                assert mac.post(path + "/LIN-42/link-pr", json=project | {"pr_url": bad}).status_code == 409
            assert not [c for c in calls if c[0] == "save_comment"]

            linked = mac.post(path + "/LIN-42/link-pr", json=project | {"pr_url": pr_url})
            assert linked.status_code == 200 and linked.json()["linked"]
            assert [c for c in calls if c[0] == "save_comment"] == [
                ("save_comment", {"issueId": "LIN-42", "body": f"Pull request: {pr_url}"})
            ]
    finally:
        set_global_source("test_other", None)
        set_global_source("hosts_trackers", None)


async def test_pagination_cap_and_after_cursor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_keychain(monkeypatch)
    _seed_tokens()
    seen_after: list[str] = []
    tools = [{"name": "list_issues", "inputSchema": {"type": "object", "properties": {"after": {}}}}]
    scenario = {"mode": "closed_cap"}

    def on_call(name: str, args: dict[str, Any]) -> tuple[Any, bool]:
        del name
        idx = 1 if "after" not in args else int(args["after"][-8:-4])
        if "after" in args:
            seen_after.append(args["after"])
        next_cursor = f"eyJpZCI6IjAwMDAwMDAwMDAwMDAw{idx + 1:04d}fQ=="
        state_name = "Done" if scenario["mode"] == "closed_cap" else "Todo"
        issues = [
            {"identifier": f"LIN-{(idx - 1) * 30 + n}", "title": "Item", "state": {"name": state_name}}
            for n in range(1, 31)
        ]
        if scenario["mode"] == "missing_cursor" and idx == 10:
            return {"issues": issues, "pageInfo": {"hasNextPage": True, "endCursor": None}}, False
        if scenario["mode"] == "repeat_cursor" and idx == 10:
            return {"issues": issues, "pageInfo": {"hasNextPage": True, "endCursor": args["after"]}}, False
        return {"issues": issues, "pageInfo": {"hasNextPage": True, "endCursor": next_cursor}}, False

    linear = LinearHost(
        transport=_make_mcp_transport(tools, on_call),
        oauth_transport=_make_oauth_transport(),
        resolver=_public_resolver,
    )
    try:
        empty_open = await linear.list_issues(str(tmp_path), state="open", page=1)
        assert empty_open.issues == [] and empty_open.has_more is False
        assert seen_after[0] == "eyJpZCI6IjAwMDAwMDAwMDAwMDAw0002fQ=="

        scenario["mode"] = "open_cap"
        first = await linear.list_issues(str(tmp_path), state="all", page=1)
        assert len(first.issues) == 30 and first.has_more is True
        tenth = await linear.list_issues(str(tmp_path), state="all", page=10)
        assert len(tenth.issues) == 30 and tenth.has_more is False
        eleventh = await linear.list_issues(str(tmp_path), state="all", page=11)
        assert eleventh.issues == [] and eleventh.has_more is False

        for mode in ("missing_cursor", "repeat_cursor"):
            scenario["mode"] = mode
            capped = await linear.list_issues(str(tmp_path), state="all", page=10)
            assert len(capped.issues) == 30 and capped.has_more is False
    finally:
        set_global_source("hosts_trackers", None)


async def test_create_and_update_partial_or_uuid_replies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_keychain(monkeypatch)
    _seed_tokens()
    mode = {"case": "uuid_with_url"}

    def on_call(name: str, args: dict[str, Any]) -> tuple[Any, bool]:
        if name == "save_issue" and "id" not in args:
            if mode["case"] == "uuid_with_url":
                return {"id": _UUID, "title": args["title"], "url": "https://linear.app/team/issue/LIN-45"}, False
            return {"id": _UUID, "title": args["title"]}, False
        if name == "save_issue" and "id" in args:
            if mode["case"] == "partial_update":
                return {"identifier": args["id"], "state": "Done"}, False
            return "Issue updated", False
        if name == "get_issue":
            return {"identifier": "LIN-45", "title": "Fetched task", "state": {"name": "Todo"}}, False
        return "unexpected", True

    try:
        tools_with_get = [
            {"name": "save_issue", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "get_issue", "inputSchema": {"type": "object", "properties": {}}},
        ]
        with_get = LinearHost(
            project="LIN",
            transport=_make_mcp_transport(tools_with_get, on_call),
            oauth_transport=_make_oauth_transport(),
            resolver=_public_resolver,
        )
        assert (await with_get.create_issue(str(tmp_path), "New")).number == "LIN-45"
        mode["case"] = "uuid_only"
        fetched = await with_get.create_issue(str(tmp_path), "New")
        assert fetched.number == "LIN-45" and fetched.title == "Fetched task"

        tools_no_get = [{"name": "save_issue", "inputSchema": {"type": "object", "properties": {}}}]
        no_get = LinearHost(
            project="LIN",
            transport=_make_mcp_transport(tools_no_get, on_call),
            oauth_transport=_make_oauth_transport(),
            resolver=_public_resolver,
        )
        mode["case"] = "uuid_only"
        uuid_issue = await no_get.create_issue(str(tmp_path), "New")
        assert uuid_issue.number == _UUID and uuid_issue.title == "New"

        mode["case"] = "partial_update"
        partial = await no_get.update_issue(str(tmp_path), "LIN-42", state="closed", labels=["done"])
        assert partial.number == "LIN-42" and partial.state == "closed" and partial.labels == ["done"]

        mode["case"] = "text_update"
        plain_reply = await no_get.update_issue(str(tmp_path), "LIN-42", state="closed", labels=["done"])
        assert plain_reply.number == "LIN-42" and plain_reply.state == "closed" and plain_reply.labels == ["done"]
    finally:
        set_global_source("hosts_trackers", None)


async def test_legacy_tool_names_and_error_scrubbing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_keychain(monkeypatch)
    _seed_tokens()
    (tmp_path / ".env").write_text("API_KEY=my-test-linear-env-key\n")
    calls: list[tuple[str, dict[str, Any]]] = []
    tools = [
        {"name": "list_issues", "inputSchema": {"type": "object", "properties": {"after": {}}}},
        {"name": "create_issue", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "update_issue", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "create_comment", "inputSchema": {"type": "object", "properties": {}}},
    ]
    mode = {"error": ""}

    def on_call(name: str, args: dict[str, Any]) -> tuple[Any, bool]:
        calls.append((name, args))
        if mode["error"]:
            return mode["error"], True
        if name == "create_issue":
            return {"identifier": "ENG-9", "title": args["title"], "state": "open"}, False
        if name == "update_issue":
            return {"identifier": args["id"], "title": "Updated", "state": "closed"}, False
        if name == "create_comment":
            return {"ok": True}, False
        return {"issues": []}, False

    linear = LinearHost(
        project="ENG",
        transport=_make_mcp_transport(tools, on_call),
        oauth_transport=_make_oauth_transport(),
        resolver=_public_resolver,
    )
    monkeypatch.setitem(ADAPTERS, "linear", linear)
    app, cfg = _make_app(tmp_path)
    try:
        created = await linear.create_issue(str(tmp_path), "Legacy create")
        assert created.number == "ENG-9"
        updated = await linear.update_issue(str(tmp_path), "ENG-9", state="closed")
        assert updated.state == "closed"
        await linear.link_pr(str(tmp_path), "ENG-9", "https://github.com/org/repo/pull/9")
        assert [c[0] for c in calls] == ["create_issue", "update_issue", "create_comment"]

        mode["error"] = f"boom {_ACCESS}"
        with pytest.raises(HostProblem) as exc:
            await linear.list_issues(str(tmp_path))
        assert _ACCESS not in str(exc.value)

        mode["error"] = "Query rejected: my-test-linear-env-key"
        with pytest.raises(HostProblem) as env_exc:
            await linear.list_issues(str(tmp_path))
        assert "my-test-linear-env-key" not in str(env_exc.value)
        with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}) as mac:
            resp = mac.get("/api/project/issues", params={"path": str(tmp_path), "tracker": "linear"})
            assert resp.status_code == 409
            assert "my-test-linear-env-key" not in resp.text

        mode["error"] = "HTTP 401 unauthorized"
        with pytest.raises(HostAuthError):
            await linear.list_issues(str(tmp_path))

        mode["error"] = "issue not found"
        with pytest.raises(HostNotFound):
            await linear.update_issue(str(tmp_path), "ENG-404", state="closed")
    finally:
        set_global_source("hosts_trackers", None)


async def test_mac_can_start_cancel_complete_and_clear_linear_sign_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    saved, _ = _patch_keychain(monkeypatch)
    opened = []

    async def fake_open(url: str) -> bool:
        opened.append(url)
        return True

    linear = LinearHost(oauth_transport=_make_oauth_transport(), resolver=_public_resolver, open_url=fake_open)
    monkeypatch.setitem(ADAPTERS, "linear", linear)
    app, cfg = _make_app(tmp_path)
    path = "/api/hosts/linear/sign-in"
    with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}, client=("127.0.0.1", 50000)) as mac:
        def status():
            response = mac.get("/api/hosts")
            assert _ACCESS not in response.text and _REFRESH not in response.text
            return next(host for host in response.json()["hosts"] if host["id"] == "linear")

        assert status()["auth_state"] == "signed_out" and not opened
        pending = mac.post(path)
        assert pending.json()["auth_state"] == "waiting"
        assert pending.json()["sign_in"]["link"] == opened[0]
        assert status()["sign_in"]["state"] == "waiting"
        assert mac.delete(path).json()["auth_state"] == "signed_out"
        assert not linear._managers and not saved
        assert mac.post(path).json()["auth_state"] == "waiting"
        query = parse_qs(urlsplit(opened[1]).query)
        reply = await _raw_get(f"{query['redirect_uri'][0]}?code=code-1&state={query['state'][0]}")
        assert reply.startswith("HTTP/1.1 200")
        for _ in range(100):
            if status()["signed_in"]:
                break
            await asyncio.sleep(0.01)
        assert status()["auth_state"] == "signed_in"
        # An old cancel arriving after completion cannot clear the credential.
        assert mac.delete(path).json()["signed_in"]
        assert mac.post("/api/hosts/linear/token", json={"clear": True}).json()["has_token"] is False
        assert not saved and status()["auth_state"] == "signed_out"
        assert mac.post(path).json()["auth_state"] == "waiting"
    assert not linear._managers
