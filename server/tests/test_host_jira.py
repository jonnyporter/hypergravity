"""Tests for the Jira issue tracker adapter."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from hypergravity_server import host_keys
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import get_global_values, set_global_source
from hypergravity_server.hosts import ADAPTERS, HostAuthError, HostNotFound, HostNotSupported, HostProblem, host_for_folder
from hypergravity_server.hosts import jira as jira_mod
from hypergravity_server.hosts.jira import _NEED_EMAIL, _REDIRECTED, JiraHost, adf_to_text
from tests.test_workers_api import _make_app

_JIRA_URL = "https://acme.atlassian.net"
_SELF_HOSTED_URL = "https://jira.example.com"
_EMAIL = "sam@example.com"
_TOKEN = "jira-test-token-value-1234"


class _SlowStream(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(50):
            await asyncio.sleep(0.02)
            yield b" "


async def _public_resolve(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


async def _private_resolve(_host: str, _port: int) -> list[str]:
    return ["127.0.0.1"]


def _patch_keys(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    saved: dict[str, str] = {}
    store = Mock(set=saved.__setitem__, get=saved.get, delete=saved.pop)
    keys = host_keys.HostKeys()
    monkeypatch.setattr(host_keys, "STORE", store)
    monkeypatch.setattr(host_keys, "keys", keys)
    monkeypatch.setattr("hypergravity_server.host_api.keys", keys)
    monkeypatch.setattr("hypergravity_server.main.host_keys", keys)
    monkeypatch.setattr(host_keys, "get_config_path", lambda: tmp_path / "config.json")
    return saved


def _sample_issue(key: str = "PAY-108", **fields_extra: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "summary": "<b>Fix</b>\u200b retry loop",
        "description": {
            "type": "doc",
            "version": 1,
            "content": [
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "Retry fails with "},
                        {"type": "text", "text": "429", "marks": [{"type": "code"}]},
                        {"type": "text", "text": ". <script>alert(1)</script>\u202e"},
                    ],
                },
                {
                    "type": "bulletList",
                    "content": [
                        {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Add backoff"}]}]},
                    ],
                },
            ],
        },
        "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
        "labels": ["backend", "bug\u200b"],
        "reporter": {"displayName": "Sam", "emailAddress": "sam-private@example.com"},
        "updated": "2026-12-25T10:00:00.000+0000",
    }
    fields.update(fields_extra)
    return {"id": "10001", "key": key, "fields": fields}


def test_adf_to_text_flattens_blocks_and_skips_unsafe_nodes() -> None:
    doc = {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "heading", "content": [{"type": "text", "text": "Billing"}]},
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "See "},
                    {"type": "inlineCard", "attrs": {"url": "https://example.com/spec"}},
                    {"type": "text", "text": " and "},
                    {"type": "inlineCard", "attrs": {"url": "javascript:alert(1)"}},
                    {"type": "inlineCard", "attrs": {"url": "https://u:p@example.com/secret"}},
                    {"type": "hardBreak"},
                    {"type": "mention", "attrs": {"text": "@Alex"}},
                    {"type": "text", "text": " "},
                    {"type": "date", "attrs": {"timestamp": "1735171200000"}},
                    {"type": "text", "text": " "},
                    {"type": "status", "attrs": {"text": "OPEN"}},
                ],
            },
            {
                "type": "orderedList",
                "content": [
                    {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "First"}]}]},
                    {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Second"}]}]},
                ],
            },
            {
                "type": "taskList",
                "content": [
                    {"type": "taskItem", "attrs": {"state": "DONE"}, "content": [{"type": "text", "text": "Checked"}]},
                    {"type": "taskItem", "attrs": {"state": "TODO"}, "content": [{"type": "text", "text": "Ship"}]},
                ],
            },
            {
                "type": "table",
                "content": [
                    {
                        "type": "tableRow",
                        "content": [
                            {"type": "tableHeader", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Key"}]}]},
                            {"type": "tableHeader", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Value"}]}]},
                        ],
                    },
                    {
                        "type": "tableRow",
                        "content": [
                            {"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "a"}]}]},
                            {"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "b"}]}]},
                        ],
                    },
                ],
            },
            {"type": "mediaSingle", "content": [{"type": "media", "attrs": {"url": "https://evil.example/x"}}]},
            {"type": "extension", "attrs": {"parameters": {"secret": "omit-me"}}},
        ],
    }
    text = adf_to_text(doc)
    assert "Billing" in text
    assert "https://example.com/spec" in text
    assert "javascript:" not in text and "u:p@" not in text
    assert "@Alex 2024-12-26 OPEN" in text
    assert "1. First\n2. Second" in text
    assert "[x] Checked\n[ ] Ship" in text
    assert "Key | Value\na | b" in text
    assert "evil.example" not in text and "omit-me" not in text

    nested: dict[str, Any] = {"type": "text", "text": "too deep"}
    for _ in range(50):
        nested = {"type": "blockquote", "content": [nested]}
    assert adf_to_text(nested) == ""


async def test_registry_keychain_and_pr_methods_unsupported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_keys(monkeypatch, tmp_path)
    adapter = ADAPTERS["jira"]
    assert isinstance(adapter, JiraHost)
    assert adapter.id == "jira"
    assert adapter.name == "Jira"
    assert adapter.priority == 50
    assert adapter.supports_issues is True
    assert adapter.supports_pull_requests is False
    assert adapter.auth_kind == "token"
    assert not adapter.matches_remote("https://acme.atlassian.net/acme/repo.git")
    assert await host_for_folder(str(tmp_path)) is None

    other = Values()
    other.remember("OTHER", "a-test-other-secret")
    set_global_source("test_jira_other", other)
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    try:
        with TestClient(app, headers=headers) as mac:
            hosts = {h["id"]: h for h in mac.get("/api/hosts").json()["hosts"]}
            assert hosts["jira"]["auth_kind"] == "token"
            assert hosts["jira"]["cli"] is None
            assert hosts["jira"]["sign_in_command"] is None
            assert hosts["jira"]["supports_pull_requests"] is False
            assert not hosts["jira"]["signed_in"]

            project = {"path": str(tmp_path)}
            binding = {
                "host_kind": "github",
                "tracker_kind": "jira",
                "tracker_url": _JIRA_URL,
                "tracker_project": "PAY",
                "tracker_account": "sam",
            }
            assert mac.patch("/api/project", params=project, json=binding).status_code == 200
            saved = mac.post(
                "/api/hosts/jira/token",
                json={"token": _TOKEN, "url": _JIRA_URL, "account": "sam"},
            )
            assert saved.status_code == 200
            assert saved.headers["Cache-Control"] == "no-store"
            assert saved.json()["has_token"] is True
            assert _TOKEN not in saved.text + mac.get("/api/hosts").text

            redacted = get_global_values().out_of(f"{_TOKEN} a-test-other-secret")
            assert _TOKEN not in redacted and "a-test-other-secret" not in redacted

            changed = mac.patch("/api/project", params=project, json={"tracker_url": "https://other.atlassian.net"})
            assert changed.status_code == 200
            assert not host_keys.keys.has("jira")

            email_saved = mac.post(
                "/api/hosts/jira/token",
                json={"token": _TOKEN, "url": _JIRA_URL, "account": _EMAIL},
            )
            assert email_saved.status_code == 200
            assert host_keys.keys.token("jira", _JIRA_URL, _EMAIL) == _TOKEN
        assert _TOKEN.encode() not in (tmp_path / "test.db").read_bytes()
    finally:
        set_global_source("test_jira_other", None)

    for call in (
        adapter.view_request(str(tmp_path), 1),
        adapter.list_requests(str(tmp_path)),
        adapter.merge_request(str(tmp_path), 1),
        adapter.set_ready(str(tmp_path), 1),
        adapter.close_request(str(tmp_path), 1),
        adapter.reopen_request(str(tmp_path), 1),
        adapter.set_auto_merge(str(tmp_path), 1, True),
        adapter.reply_to_thread(str(tmp_path), 1, "t", "hi"),
        adapter.set_reviewers(str(tmp_path), 1, ["sam"]),
        adapter.update_base(str(tmp_path), 1, "main"),
        adapter.publish_repo(str(tmp_path), "repo"),
    ):
        with pytest.raises(HostNotSupported):
            await call


async def test_auth_modes_validation_redirects_and_error_scrubbing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_keys(monkeypatch, tmp_path)
    seen_auth: list[str] = []
    seen_hosts: list[str] = []
    status_code = 200
    response_body: Any = {"issues": [], "isLast": True}
    response_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization", ""))
        seen_hosts.append(request.headers.get("Host", ""))
        return httpx.Response(status_code, json=response_body, headers=response_headers)

    transport = httpx.MockTransport(handler)
    unbound = JiraHost(transport=transport, resolver=_public_resolve)
    with pytest.raises(HostProblem):
        await unbound.list_issues(str(tmp_path))

    for bad_url in (
        "http://acme.atlassian.net",
        "https://user:pass@acme.atlassian.net",
        "https://acme.atlassian.net/a/../b",
        "https://acme.atlassian.net?x=1",
    ):
        with pytest.raises(HostProblem):
            unbound.for_project(bad_url, "PAY")
    with pytest.raises(HostProblem):
        unbound.for_project(_JIRA_URL, "../bad")

    bound = unbound.for_project(_JIRA_URL, "pay")
    assert bound._project == "PAY"
    assert unbound._url is None and unbound._project is None

    # Private DNS resolution is blocked before sending.
    private_host = JiraHost(url=_JIRA_URL, project="PAY", transport=transport, resolver=_private_resolve)
    host_keys.keys.save("jira", _TOKEN, _JIRA_URL, _EMAIL)
    with pytest.raises(HostProblem):
        await private_host.list_issues(str(tmp_path), account=_EMAIL)
    assert seen_auth == []

    # Cloud email account uses HTTP Basic auth.
    await bound.list_issues(str(tmp_path), account=_EMAIL)
    expected_blob = base64.b64encode(f"{_EMAIL}:{_TOKEN}".encode("utf-8")).decode("ascii")
    assert seen_auth[-1] == f"Basic {expected_blob}"
    assert seen_hosts[-1] == "acme.atlassian.net"

    # Cloud host refuses missing/non-email account instead of sending Bearer.
    host_keys.keys.save("jira", _TOKEN, _JIRA_URL, None)
    count_before = len(seen_auth)
    with pytest.raises(HostProblem) as email_exc:
        await bound.list_issues(str(tmp_path), account=None)
    assert str(email_exc.value) == _NEED_EMAIL
    assert len(seen_auth) == count_before

    host_keys.keys.save("jira", _TOKEN, _JIRA_URL, "sam")
    with pytest.raises(HostProblem) as non_email_exc:
        await bound.list_issues(str(tmp_path), account="sam")
    assert str(non_email_exc.value) == _NEED_EMAIL
    assert len(seen_auth) == count_before

    # Self-hosted Jira without email account uses HTTP Bearer auth.
    self_hosted = unbound.for_project(_SELF_HOSTED_URL, "PAY")
    host_keys.keys.save("jira", _TOKEN, _SELF_HOSTED_URL, None)
    await self_hosted.list_issues(str(tmp_path), account=None)
    assert seen_auth[-1] == f"Bearer {_TOKEN}"

    # 401/403 raises HostAuthError without leaking token.
    host_keys.keys.save("jira", _TOKEN, _JIRA_URL, _EMAIL)
    status_code = 401
    response_body = {"errorMessages": [f"bad key {_TOKEN} {expected_blob}"]}
    with pytest.raises(HostAuthError) as auth_exc:
        await bound.list_issues(str(tmp_path), account=_EMAIL)
    assert _TOKEN not in str(auth_exc.value) and expected_blob not in str(auth_exc.value)

    # 400 error scrubs echoed token and Basic credential blob.
    status_code = 400
    response_body = {"errorMessages": [f"failed with {_TOKEN} and {expected_blob}"]}
    with pytest.raises(HostProblem) as bad_exc:
        await bound.list_issues(str(tmp_path), account=_EMAIL)
    assert _TOKEN not in str(bad_exc.value) and expected_blob not in str(bad_exc.value)

    # Slash-containing Basic credential blob is scrubbed in issue fields and when split by HTML near limit=240.
    short_email = "a@b.co"
    short_token = "1?34?67?"
    short_blob = base64.b64encode(f"{short_email}:{short_token}".encode("utf-8")).decode("ascii")
    assert short_blob == "YUBiLmNvOjE/MzQ/Njc/"
    host_keys.keys.save("jira", short_token, _JIRA_URL, short_email)
    status_code = 400
    response_body = {"errorMessages": ["x" * 225 + "<b>YUBiL</b>mNvOjE/MzQ/Njc/"]}
    with pytest.raises(HostProblem) as split_exc:
        await bound.list_issues(str(tmp_path), account=short_email)
    for leaked in (short_blob, "YUBiL", "mNvOjE/Mz"):
        assert leaked not in str(split_exc.value)

    status_code = 200
    response_body = {
        "issues": [
            _sample_issue(
                "PAY-200",
                summary=f"Leak {short_blob}",
                description={"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": f"Body {short_blob}"}]}]},
                labels=[short_blob],
                reporter={"displayName": f"User {short_blob}"},
            )
        ],
        "isLast": True,
    }
    scrubbed_page = await bound.list_issues(str(tmp_path), account=short_email)
    assert short_blob not in scrubbed_page.model_dump_json()

    # Redirects are refused with _REDIRECTED instead of forwarding auth headers or bodies.
    host_keys.keys.save("jira", _TOKEN, _JIRA_URL, _EMAIL)
    count_before = len(seen_auth)
    status_code = 302
    response_body = {}
    response_headers = {"Location": "https://evil.example/steal"}
    with pytest.raises(HostProblem) as redir_exc:
        await bound.list_issues(str(tmp_path), account=_EMAIL)
    assert str(redir_exc.value) == _REDIRECTED
    assert len(seen_auth) == count_before + 1

    # Slow-drip response hits overall wall-clock timeout while reading the body.
    monkeypatch.setattr(jira_mod, "_REQUEST_TIMEOUT", 0.05)
    slow_host = JiraHost(
        url=_JIRA_URL,
        project="PAY",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, stream=_SlowStream())),
        resolver=_public_resolve,
    )
    with pytest.raises(HostProblem, match="request timed out"):
        await slow_host.list_issues(str(tmp_path), account=_EMAIL)

    # Unavailable Keychain item reports signed_out and refuses requests.
    host_keys.keys.unavailable.add("jira")
    assert (await bound.status(str(tmp_path), account=_EMAIL)).signed_in is False
    with pytest.raises(HostAuthError):
        await bound.list_issues(str(tmp_path), account=_EMAIL)


async def test_list_create_update_and_transitions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_keys(monkeypatch, tmp_path)
    host_keys.keys.save("jira", _TOKEN, _JIRA_URL, _EMAIL)
    calls: list[tuple[str, str, dict[str, Any] | None]] = []
    transitions: list[dict[str, Any]] = [
        {"id": "99", "name": "Won't Reopen", "to": {"name": "Archived", "statusCategory": {"key": "done"}}},
        {"id": "11", "name": "To Do", "to": {"name": "To Do", "statusCategory": {"key": "new"}}},
        {"id": "21", "name": "In Progress", "to": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}}},
        {"id": "41", "name": "Won't Do", "to": {"name": "Won't Do", "statusCategory": {"key": "done"}}},
        {"id": "31", "name": "Done", "to": {"name": "Done", "statusCategory": {"key": "done"}}},
    ]
    current_status = {"name": "In Progress", "statusCategory": {"key": "indeterminate"}}
    search_mode = "normal"
    get_111_status = 200

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/rest/api/3/search/jql":
            if search_mode == "missing_token":
                return httpx.Response(200, json={"issues": [_sample_issue("PAY-108")], "isLast": False})
            if search_mode == "oversized_last":
                return httpx.Response(200, json={"issues": [_sample_issue("PAY-108"), _sample_issue("PAY-109")], "isLast": True})
            if search_mode == "cap":
                return httpx.Response(200, json={"issues": [_sample_issue("PAY-108")], "nextPageToken": f"tok-{len(calls)}", "isLast": False})
            if body and body.get("nextPageToken") == "page2":
                return httpx.Response(200, json={"issues": [_sample_issue("PAY-109")], "isLast": True})
            return httpx.Response(200, json={"issues": [_sample_issue("PAY-108")], "nextPageToken": "page2", "isLast": False})
        if request.method == "POST" and request.url.path == "/rest/api/3/issue":
            return httpx.Response(201, json={"id": "10002", "key": "PAY-110" if get_111_status == 200 else "PAY-111"})
        if request.method == "GET" and request.url.path == "/rest/api/3/issue/PAY-110":
            return httpx.Response(200, json=_sample_issue("PAY-110", summary="New task"))
        if request.method == "GET" and request.url.path == "/rest/api/3/issue/PAY-111":
            return httpx.Response(get_111_status, json={"errorMessages": ["Forbidden"]})
        if request.method == "PUT" and request.url.path == "/rest/api/3/issue/PAY-108":
            return httpx.Response(204)
        if request.method == "GET" and request.url.path == "/rest/api/3/issue/PAY-108/transitions":
            return httpx.Response(200, json={"transitions": transitions})
        if request.method == "POST" and request.url.path == "/rest/api/3/issue/PAY-108/transitions":
            return httpx.Response(204)
        if request.method == "GET" and request.url.path == "/rest/api/3/issue/PAY-108":
            return httpx.Response(200, json=_sample_issue("PAY-108", status=current_status, labels=["fixed"]))
        if request.method == "GET" and request.url.path == "/rest/api/3/issue/PAY-404":
            return httpx.Response(404, json={"errorMessages": ["Issue does not exist"]})
        return httpx.Response(404, json={})

    host = JiraHost(
        url=_JIRA_URL,
        project="PAY",
        transport=httpx.MockTransport(handler),
        resolver=_public_resolve,
    )
    assert (await host.status(str(tmp_path), account=_EMAIL)).signed_in is True

    # JQL escapes quotes and backslashes and paginates using nextPageToken.
    page2 = await host.list_issues(str(tmp_path), query='a "quoted" \\ term', state="open", page=2, page_size=1, account=_EMAIL)
    assert [i.number for i in page2.issues] == ["PAY-109"]
    assert page2.tracker == "jira" and page2.has_more is False
    jql = calls[0][2]["jql"]  # type: ignore[index]
    assert 'project = "PAY"' in jql and "statusCategory != Done" in jql
    assert r'text ~ "a \"quoted\" \\ term"' in jql

    # Out-of-range page stops cleanly when isLast is True.
    page3 = await host.list_issues(str(tmp_path), page=3, page_size=1, account=_EMAIL)
    assert page3.issues == [] and page3.has_more is False

    # Missing nextPageToken and page cap never report phantom has_more; final oversized page keeps all items.
    search_mode = "missing_token"
    assert (await host.list_issues(str(tmp_path), page=1, page_size=1, account=_EMAIL)).has_more is False
    search_mode = "oversized_last"
    oversized = await host.list_issues(str(tmp_path), page=1, page_size=1, account=_EMAIL)
    assert [i.number for i in oversized.issues] == ["PAY-108", "PAY-109"] and oversized.has_more is False
    search_mode = "cap"
    capped = await host.list_issues(str(tmp_path), page=20, page_size=1, account=_EMAIL)
    assert capped.has_more is False
    search_mode = "normal"

    # Secrets and whitespace labels are rejected before calling Jira.
    before = len(calls)
    with pytest.raises(HostProblem, match="may contain secrets"):
        await host.create_issue(str(tmp_path), "Fix token=sk-1234567890abcdef123456", account=_EMAIL)
    with pytest.raises(HostProblem):
        await host.create_issue(str(tmp_path), "Fix", labels=["bad label"], account=_EMAIL)
    with pytest.raises(HostProblem):
        await host.update_issue(str(tmp_path), "../escape", state="closed", account=_EMAIL)
    assert len(calls) == before

    created = await host.create_issue(str(tmp_path), "New task", "Line 1\nLine 2", labels=["bug"], account=_EMAIL)
    assert created.number == "PAY-110" and created.url == f"{_JIRA_URL}/browse/PAY-110"
    create_body = next(body for method, path, body in calls if method == "POST" and path == "/rest/api/3/issue")
    assert create_body["fields"]["description"]["type"] == "doc"  # type: ignore[index]

    # Follow-up GET 403 on a write-only token returns fallback Issue instead of failing after creation.
    get_111_status = 403
    fallback_created = await host.create_issue(str(tmp_path), "Write only task", "Body text", labels=["new"], account=_EMAIL)
    assert fallback_created.number == "PAY-111" and fallback_created.title == "Write only task"
    get_111_status = 200

    # Matching open state only updates labels without touching transitions.
    before_open = len(calls)
    same_open = await host.update_issue(str(tmp_path), "PAY-108", state="open", labels=["urgent"], account=_EMAIL)
    assert same_open.state == "open"
    open_calls = calls[before_open:]
    assert not any(path.endswith("/transitions") for _, path, _ in open_calls)
    assert ("PUT", "/rest/api/3/issue/PAY-108", {"fields": {"labels": ["urgent"]}}) in open_calls

    # Closing an open issue prefers "Done" ("31") over "Won't Do" ("41").
    before_close = len(calls)
    updated = await host.update_issue(str(tmp_path), "pay-108", state="closed", labels=["fixed"], account=_EMAIL)
    close_calls = calls[before_close:]
    assert ("POST", "/rest/api/3/issue/PAY-108/transitions", {"transition": {"id": "31"}}) in close_calls
    assert ("PUT", "/rest/api/3/issue/PAY-108", {"fields": {"labels": ["fixed"]}}) in close_calls
    assert updated.labels == ["fixed"]

    # Already-closed issue skips transitions completely.
    current_status = {"name": "Done", "statusCategory": {"key": "done"}}
    before_same_closed = len(calls)
    same = await host.update_issue(str(tmp_path), "PAY-108", state="closed", account=_EMAIL)
    assert same.state == "closed"
    assert not any(path.endswith("/transitions") for _, path, _ in calls[before_same_closed:])

    # Reopening skips "Won't Reopen" (done category, id "99") and picks "To Do" ("11").
    before_reopen = len(calls)
    await host.update_issue(str(tmp_path), "PAY-108", state="open", account=_EMAIL)
    assert ("POST", "/rest/api/3/issue/PAY-108/transitions", {"transition": {"id": "11"}}) in calls[before_reopen:]

    # Open issue with no matching transition raises HostProblem without mutating labels.
    current_status = {"name": "Open", "statusCategory": {"key": "new"}}
    transitions[:] = []
    before_fail = len(calls)
    with pytest.raises(HostProblem):
        await host.update_issue(str(tmp_path), "PAY-108", state="closed", labels=["nope"], account=_EMAIL)
    assert not any(method == "PUT" for method, _, _ in calls[before_fail:])

    with pytest.raises(HostNotFound):
        await host.update_issue(str(tmp_path), "PAY-404", labels=["x"], account=_EMAIL)


def test_api_clean_issue_taint_and_explicit_link_pr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_keys(monkeypatch, tmp_path)
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization", ""))
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, body))
        if request.method == "POST" and request.url.path == "/rest/api/3/search/jql":
            return httpx.Response(
                200,
                json={
                    "issues": [
                        _sample_issue(
                            "PAY-108",
                            description={
                                "type": "doc",
                                "version": 1,
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [
                                            {"type": "text", "text": "my-jira-project-key and "},
                                            {"type": "text", "text": _TOKEN},
                                            {"type": "text", "text": " <b>bold</b><script>alert(1)</script><!-- comment-marker -->\u200b\u202e"},
                                        ],
                                    }
                                ],
                            },
                        )
                    ],
                    "isLast": True,
                },
            )
        if request.method == "POST" and request.url.path == "/rest/api/3/issue/PAY-108/comment":
            return httpx.Response(201, json={"id": "500"})
        return httpx.Response(404, json={})

    monkeypatch.setattr(
        ADAPTERS["jira"],
        "_transport",
        httpx.MockTransport(handler),
    )
    monkeypatch.setattr(ADAPTERS["jira"], "_resolver", _public_resolve)
    (tmp_path / ".env").write_text("API_KEY=my-jira-project-key\n")
    app, cfg = _make_app(tmp_path)
    with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}) as mac:
        project = {"path": str(tmp_path)}
        # Unbound Jira returns 409 rather than querying an empty URL.
        assert mac.get("/api/project/issues", params=project | {"tracker": "jira"}).status_code == 409

        # Uses self-hosted HTTPS URL here because PATCH /api/project rejects email tracker_account (see ANSWER.md).
        binding = {
            "host_kind": "github",
            "tracker_kind": "jira",
            "tracker_url": _SELF_HOSTED_URL,
            "tracker_project": "PAY",
            "tracker_account": "sam",
        }
        assert mac.patch("/api/project", params=project, json=binding).status_code == 200
        assert mac.post("/api/hosts/jira/token", json={"token": _TOKEN, "url": _SELF_HOSTED_URL, "account": "sam"}).status_code == 200

        issues_resp = mac.get("/api/project/issues", params=project)
        assert issues_resp.status_code == 200, issues_resp.text
        assert seen_auth == [f"Bearer {_TOKEN}"]
        data = issues_resp.json()
        assert data["tracker"] == "jira"
        assert data["issues"][0]["number"] == "PAY-108"
        assert data["issues"][0]["url"] == f"{_SELF_HOSTED_URL}/browse/PAY-108"
        for leaked in (
            "<b>",
            "<script>",
            "alert(1)",
            "<!--",
            "comment-marker",
            "\u200b",
            "\u202e",
            "my-jira-project-key",
            _TOKEN,
            "sam-private@example.com",
        ):
            assert leaked not in issues_resp.text

        # Starting a session from an issue taints it and never posts a comment.
        session_resp = mac.post(
            "/api/sessions",
            json={"workspace_path": str(tmp_path), "tracker": "jira", "issue_number": "PAY-108", "model_id": "local"},
        )
        assert session_resp.status_code == 200, session_resp.text
        assert "Jira issue #PAY-108" in app.state.work.tainted_by(session_resp.json()["id"])
        assert not any(path.endswith("/comment") for _, path, _ in calls)

        # Invalid PR URLs are refused without posting.
        pr_url = "https://github.com/org/repo/pull/42"
        for bad in (pr_url + "?token=abc", pr_url.replace("https", "http"), "https://a:b@github.com/org/repo/pull/42"):
            assert mac.post("/api/project/issues/PAY-108/link-pr", json=project | {"pr_url": bad}).status_code == 409
        assert not any(path.endswith("/comment") for _, path, _ in calls)

        # Explicit link-pr posts an ADF comment with a link mark.
        linked = mac.post("/api/project/issues/PAY-108/link-pr", json=project | {"pr_url": pr_url})
        assert linked.status_code == 200, linked.text
        assert linked.json() == {"linked": True, "pr_url": pr_url, "tracker": "jira", "issue": "PAY-108"}
        method, path, body = calls[-1]
        assert (method, path) == ("POST", "/rest/api/3/issue/PAY-108/comment")
        nodes = body["body"]["content"][0]["content"]  # type: ignore[index]
        assert nodes[1]["marks"] == [{"type": "link", "attrs": {"href": pr_url}}]
