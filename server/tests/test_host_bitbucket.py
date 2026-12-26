"""Bitbucket Cloud REST v2 adapter: scoped Keychain tokens, PRs, build statuses, optional issues, and taint."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from hypergravity_server import host_keys
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import get_global_values, set_global_source
from hypergravity_server.hosts import (
    ADAPTERS,
    HostAuthError,
    HostConflict,
    HostNotFound,
    HostNotSupported,
    HostProblem,
    host_for_folder,
    host_status,
)
from hypergravity_server.hosts import bitbucket as bitbucket_mod
from hypergravity_server.hosts.bitbucket import BitbucketHost, _read_issue, read_pull_request
from tests.test_workers_api import _make_app

_REAL_ASYNC_CLIENT = httpx.AsyncClient
_TOKEN = "bb-test-scoped-token-9f3a2c"
_REPO_BASE = "/2.0/repositories/team/app"


def _patch_client(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped_handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        assert kwargs.get("follow_redirects") is False
        assert kwargs.get("trust_env") is False
        return _REAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(wrapped_handler), **kwargs)

    proxy = SimpleNamespace(
        AsyncClient=factory,
        TimeoutException=httpx.TimeoutException,
        HTTPError=httpx.HTTPError,
        Response=httpx.Response,
        Request=httpx.Request,
    )
    monkeypatch.setattr(bitbucket_mod, "httpx", proxy)
    return seen


def _patch_token_store(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, str], Mock]:
    saved: dict[str, str] = {}
    store = Mock(set=saved.__setitem__, get=saved.get, delete=saved.pop)
    values = Values()
    monkeypatch.setattr(host_keys, "STORE", store)
    monkeypatch.setattr(host_keys, "VALUES", values)
    monkeypatch.setattr(host_keys, "keys", host_keys.HostKeys())
    monkeypatch.setattr("hypergravity_server.host_api.keys", host_keys.keys)
    monkeypatch.setattr("hypergravity_server.main.host_keys", host_keys.keys)
    return saved, store


def _pr_payload(
    *,
    pr_id: int = 12,
    state: str = "OPEN",
    head_hash: str = "a1b2c3d4e5f6",
    draft: bool = False,
    title: str = "Fix retry loop",
    description: str = "Details",
    participants: list[dict[str, Any]] | None = None,
    reviewers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": pr_id,
        "title": title,
        "description": description,
        "state": state,
        "draft": draft,
        "source": {"branch": {"name": "fix/retry"}, "commit": {"hash": head_hash}},
        "destination": {"branch": {"name": "main"}},
        "author": {"display_name": "Sam Lee"},
        "reviewers": reviewers or [],
        "participants": participants or [],
        "links": {"html": {"href": f"https://bitbucket.org/team/app/pull-requests/{pr_id}"}},
        "updated_on": "2026-12-26T10:00:00Z",
    }


def test_discovery_remote_matching_and_project_binding() -> None:
    adapter = ADAPTERS["bitbucket"]
    assert isinstance(adapter, BitbucketHost)
    assert adapter.priority == 60
    assert adapter.auth_kind == "token"
    assert adapter.supports_issues is True
    assert adapter.supports_pull_requests is True
    assert adapter._url is None and adapter._project is None

    assert adapter.matches_remote("git@bitbucket.org:team/app.git")
    assert adapter.matches_remote("https://bitbucket.org/team/app.git")
    assert adapter.matches_remote("ssh://git@bitbucket.org/team/app")
    assert not adapter.matches_remote("https://bitbucket.org.evil.com/team/app")
    assert not adapter.matches_remote("https://notbitbucket.org/team/app")
    assert not adapter.matches_remote("git@github.com:team/app.git")

    bound = adapter.for_project("https://bitbucket.org", "team/app")
    assert bound is not adapter
    assert bound._url == "https://bitbucket.org"
    assert bound._project == "team/app"
    assert adapter._url is None and adapter._project is None

    assert adapter.for_project("https://api.bitbucket.org/2.0", "team/app")._base() == "https://api.bitbucket.org/2.0"
    assert adapter.for_project(None, None) is adapter

    for bad_url in (
        "http://bitbucket.org",
        "https://other.example.com",
        "https://user:pass@bitbucket.org",
        "https://bitbucket.org:8443",
        "https://bitbucket.org/extra/path",
    ):
        with pytest.raises(HostProblem):
            adapter.for_project(bad_url, "team/app")

    for bad_repo in ("team", "team/a/b", "../app", "-team/app", "team/.."):
        with pytest.raises(HostProblem):
            adapter.for_project("https://bitbucket.org", bad_repo)


def test_keychain_scoping_origin_wipe_and_issue_taint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert host_keys.STORE.service == "net.oovra.hypergravity.hosts"
    saved, _ = _patch_token_store(monkeypatch)
    other = Values()
    other.remember("OTHER", "a-test-other-webhook")
    set_global_source("test_bb_other", other)
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    (tmp_path / ".env").write_text("API_KEY=my-bb-project-secret\n")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {_TOKEN}"
        if request.method == "GET" and request.url.path == f"{_REPO_BASE}/issues":
            return httpx.Response(
                200,
                json={
                    "values": [
                        {
                            "id": 7,
                            "title": "<b>Fix</b>\u200b retry\u202e",
                            "state": "new",
                            "kind": "bug",
                            "priority": "major",
                            "component": {"name": "api"},
                            "reporter": {"display_name": "Pat"},
                            "content": {"raw": "Leaks my-bb-project-secret and <script>x</script>"},
                            "links": {"html": {"href": "https://x:pass@bitbucket.org/team/app/issues/7"}},
                            "updated_on": "2026-12-26T09:00:00Z",
                        }
                    ],
                    "next": "https://api.bitbucket.org/2.0/repositories/team/app/issues?page=2",
                },
            )
        if request.method == "POST" and request.url.path == f"{_REPO_BASE}/issues/7/comments":
            body = json.loads(request.content)
            assert body == {"content": {"raw": "https://bitbucket.org/team/app/pull-requests/5"}}
            return httpx.Response(201, json={"id": 99})
        pytest.fail(f"Unexpected request: {request.method} {request.url}")

    seen = _patch_client(monkeypatch, handler)
    try:
        with TestClient(app, headers=headers) as mac:
            hosts = mac.get("/api/hosts").json()["hosts"]
            assert [h["id"] for h in hosts[:3]] == ["github", "gitlab", "forgejo"]
            bb = next(h for h in hosts if h["id"] == "bitbucket")
            assert bb["auth_kind"] == "token"
            assert bb["cli"] is None
            assert bb["sign_in_command"] is None
            assert bb["supports_issues"] is True and bb["supports_pull_requests"] is True
            assert not bb["signed_in"]

            project = {"path": str(tmp_path)}
            binding = {
                "host_kind": "github",
                "tracker_kind": "bitbucket",
                "tracker_url": "https://bitbucket.org",
                "tracker_project": "team/app",
                "tracker_account": "alice",
            }
            assert mac.patch("/api/project", params=project, json=binding).status_code == 200
            token_resp = mac.post(
                "/api/hosts/bitbucket/token",
                json={"token": _TOKEN, "url": "https://bitbucket.org", "account": "alice"},
            )
            assert token_resp.status_code == 200
            assert token_resp.headers["Cache-Control"] == "no-store"
            assert token_resp.json()["has_token"] is True
            assert _TOKEN not in token_resp.text + mac.get("/api/hosts").text

            redacted = get_global_values().out_of(f"{_TOKEN} a-test-other-webhook")
            assert _TOKEN not in redacted and "a-test-other-webhook" not in redacted
            assert host_keys.keys.token("bitbucket", "https://bitbucket.org", "alice") == _TOKEN
            assert host_keys.keys.token("bitbucket", None, "alice") is None
            assert host_keys.keys.token("bitbucket", "https://other.example.com", "alice") is None
            assert host_keys.keys.token("bitbucket", "https://bitbucket.org", "bob") is None

            issues_resp = mac.get("/api/project/issues", params=project)
            assert issues_resp.status_code == 200, issues_resp.text
            data = issues_resp.json()
            assert data["tracker"] == "bitbucket"
            assert data["has_more"] is True
            assert len(data["issues"]) == 1
            issue = data["issues"][0]
            assert issue["number"] == 7
            assert issue["state"] == "open"
            assert issue["labels"] == ["bug", "major", "api"]
            for forbidden in ("<b>", "\u200b", "\u202e", "my-bb-project-secret", "pass@", "<script>"):
                assert forbidden not in issues_resp.text

            pr_url = "https://bitbucket.org/team/app/pull-requests/5"
            assert len(seen) == 1
            new_session = mac.post(
                "/api/sessions",
                json={
                    "workspace_path": str(tmp_path),
                    "tracker": "bitbucket",
                    "issue_number": 7,
                    "model_id": "local",
                },
            )
            assert new_session.status_code == 200, new_session.text
            assert "Bitbucket issue #7" in app.state.work.tainted_by(new_session.json()["id"])
            assert len(seen) == 1

            link_resp = mac.post(
                "/api/project/issues/7/link-pr",
                json=project | {"pr_url": pr_url},
            )
            assert link_resp.status_code == 200, link_resp.text
            assert link_resp.json()["linked"] is True
            assert len(seen) == 2

            # Changing the tracker origin wipes the scoped Keychain token.
            changed = mac.patch(
                "/api/project",
                params=project,
                json={"tracker_url": "https://api.bitbucket.org"},
            )
            assert changed.status_code == 200
            assert not saved
        assert _TOKEN.encode() not in (tmp_path / "test.db").read_bytes()
    finally:
        set_global_source("test_bb_other", None)
        set_global_source("hosts_trackers", None)


async def test_status_repo_and_user_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_token_store(monkeypatch)
    host_keys.keys.save("bitbucket", _TOKEN, "https://bitbucket.org", "alice")
    bound = BitbucketHost(url="https://bitbucket.org", project="team/app")

    unauth = BitbucketHost(url="https://bitbucket.org", project="team/app")
    seen_none = _patch_client(monkeypatch, lambda req: pytest.fail("Should not call API without token"))
    assert (await unauth.status(str(tmp_path), account="bob")).signed_in is False
    assert seen_none == []

    def repo_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == _REPO_BASE
        return httpx.Response(200, json={"full_name": "team/app", "has_issues": True})

    _patch_client(monkeypatch, repo_handler)
    st = await bound.status(str(tmp_path), account="alice")
    assert st.installed is True and st.signed_in is True and st.account == "alice"

    def rejected_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": f"bad {_TOKEN}"}})

    _patch_client(monkeypatch, rejected_handler)
    assert (await bound.status(str(tmp_path), account="alice")).signed_in is False

    # Without a repo slug, status falls back to /user.
    unbound = BitbucketHost(url="https://bitbucket.org")
    monkeypatch.setattr("hypergravity_server.hosts.bitbucket.repo_slug", AsyncMock(return_value=None))

    def user_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/2.0/user"
        return httpx.Response(200, json={"username": "alice_bb", "display_name": "Alice"})

    _patch_client(monkeypatch, user_handler)
    user_status = await unbound.status(str(tmp_path), account="alice")
    assert user_status.signed_in is True and user_status.username == "Alice"

    # Repo 404 falls back to /user; server errors and timeouts return signed_in=False.
    def missing_repo_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == _REPO_BASE:
            return httpx.Response(404, json={"error": {"message": "not found"}})
        if request.url.path == "/2.0/user":
            return httpx.Response(200, json={"display_name": "Alice"})
        pytest.fail(f"Unexpected request: {request.url}")

    _patch_client(monkeypatch, missing_repo_handler)
    fallback_status = await bound.status(str(tmp_path), account="alice")
    assert fallback_status.signed_in is True and fallback_status.username == "Alice"

    _patch_client(monkeypatch, lambda req: httpx.Response(500, json={"error": {"message": "down"}}))
    assert (await bound.status(str(tmp_path), account="alice")).signed_in is False

    _patch_client(
        monkeypatch,
        lambda req: (_ for _ in ()).throw(httpx.ReadTimeout(f"timeout {_TOKEN}")),
    )
    assert (await bound.status(str(tmp_path), account="alice")).signed_in is False

    # Shared host_status() does not crash on a bitbucket.org remote when signed out.
    monkeypatch.setattr("hypergravity_server.git_work.current_branch", AsyncMock(return_value="main"))
    monkeypatch.setattr("hypergravity_server.git_work._remote_of", AsyncMock(return_value="origin"))
    monkeypatch.setattr("hypergravity_server.git_run.ask", AsyncMock(return_value="git@bitbucket.org:team/app.git"))
    assert isinstance(await host_for_folder(str(tmp_path)), BitbucketHost)
    shared_status = await host_status(str(tmp_path))
    assert shared_status.kind == "bitbucket" and shared_status.signed_in is False
    set_global_source("hosts_trackers", None)


async def test_pull_requests_statuses_threads_and_check_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_token_store(monkeypatch)
    host_keys.keys.save("bitbucket", _TOKEN, "https://bitbucket.org", None)
    host = BitbucketHost(url="https://bitbucket.org", project="team/app")

    def handler(request: httpx.Request) -> httpx.Response:
        # Ensure we never follow a server-supplied `next` URL to another host.
        assert request.url.host == "api.bitbucket.org"
        path = request.url.path
        if path == "/2.0/user":
            return httpx.Response(200, json={"uuid": "{1111-2222}"})
        if path == f"{_REPO_BASE}/pullrequests":
            q = request.url.params.get("q", "")
            states = request.url.params.get_list("state")
            if 'source.branch.name="fix/retry"' in q and states == ["OPEN"]:
                return httpx.Response(200, json={"values": [_pr_payload(pr_id=12)]})
            if 'source.branch.name="old/branch"' in q:
                assert request.url.params.get("sort") == "-updated_on"
                if states == ["OPEN"]:
                    return httpx.Response(200, json={"values": []})
                page_num = request.url.params.get("page", "1")
                if page_num == "1":
                    return httpx.Response(
                        200,
                        json={
                            "values": [_pr_payload(pr_id=15, state="DECLINED", head_hash="cafebabe5678")],
                            "next": "https://evil.example.com/prs?page=2",
                        },
                    )
                return httpx.Response(
                    200,
                    json={"values": [_pr_payload(pr_id=9, state="MERGED", head_hash="deadbeef1234")]},
                )
            if 'reviewers.uuid="{1111-2222}"' in q:
                return httpx.Response(200, json={"values": [_pr_payload(pr_id=14)]})
            if 'author.uuid="{1111-2222}"' in q:
                return httpx.Response(200, json={"values": [_pr_payload(pr_id=12)]})
            return httpx.Response(
                200,
                json={"values": [_pr_payload(pr_id=12)], "next": "https://evil.example.com/steal"},
            )
        if path == f"{_REPO_BASE}/pullrequests/12":
            return httpx.Response(
                200,
                json=_pr_payload(
                    pr_id=12,
                    draft=False,
                    reviewers=[{"display_name": "Reviewer"}],
                    participants=[{"state": None, "approved": False}],
                ),
            )
        if path == f"{_REPO_BASE}/pullrequests/12/statuses":
            page = request.url.params.get("page", "1")
            if page == "1":
                return httpx.Response(
                    200,
                    json={
                        "values": [
                            {
                                "key": "ci/tests",
                                "name": "Tests",
                                "state": "FAILED",
                                "description": "Old failure",
                                "updated_on": "2026-12-26T09:00:00Z",
                            },
                            {
                                "key": "ci/lint",
                                "name": "Lint",
                                "state": "STOPPED",
                                "description": "<b>Cancelled</b> run",
                                "updated_on": "2026-12-26T09:30:00Z",
                            },
                        ],
                        "next": "https://evil.example.com/statuses?page=2",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "values": [
                        {
                            "key": "ci/tests",
                            "name": "Tests",
                            "state": "SUCCESSFUL",
                            "description": "Passed rerun",
                            "updated_on": "2026-12-26T10:00:00Z",
                        },
                        {
                            "key": "ci/build",
                            "name": "Build",
                            "state": "INPROGRESS",
                            "updated_on": "2026-12-26T10:01:00Z",
                        },
                    ]
                },
            )
        if path == f"{_REPO_BASE}/pullrequests/12/comments":
            return httpx.Response(
                200,
                json={
                    "values": [
                        {
                            "id": 100,
                            "user": {"display_name": "Alice"},
                            "content": {"raw": "Check edge case"},
                            "inline": {"path": "app.py", "to": 42, "outdated": False},
                            "created_on": "2026-12-26T09:10:00Z",
                            "resolution": None,
                        },
                        {
                            "id": 101,
                            "parent": {"id": 100},
                            "user": {"display_name": "Sam"},
                            "content": {"raw": "Will update"},
                            "created_on": "2026-12-26T09:20:00Z",
                        },
                        {
                            "id": 200,
                            "user": {"display_name": "Bob"},
                            "content": {"raw": "Done"},
                            "resolution": {"user": {"display_name": "Sam"}},
                            "created_on": "2026-12-26T09:25:00Z",
                        },
                        {
                            "id": 300,
                            "deleted": True,
                            "content": {"raw": "Should not appear"},
                        },
                    ]
                },
            )
        if path == f"{_REPO_BASE}/pullrequests/999":
            return httpx.Response(404, json={"error": {"message": "not found"}})
        pytest.fail(f"Unexpected request: {request.method} {request.url}")

    _patch_client(monkeypatch, handler)

    page = await host.list_requests(str(tmp_path), view="open")
    assert len(page.requests) == 1 and page.has_more is True and page.host is None
    assert len((await host.list_requests(str(tmp_path), view="mine")).requests) == 1
    assert (await host.list_requests(str(tmp_path), view="review")).requests[0].number == 14

    detail = await host.view_request(str(tmp_path), 12, include_threads=True)
    assert detail is not None and detail.number == 12
    assert detail.head == "fix/retry" and detail.base == "main" and detail.head_sha == "a1b2c3d4e5f6"
    assert detail.failed == 1
    assert detail.waits_for == "checks"
    by_name = {c.name: c for c in detail.checks}
    assert by_name["Tests"].state == "passed"
    assert by_name["Lint"].state == "failed"
    assert by_name["Build"].state == "pending"
    assert len(detail.threads) == 2
    assert detail.unresolved_comments == 1
    assert detail.threads[0].path == "app.py" and detail.threads[0].line == 42
    assert "Check edge case" in detail.threads[0].body and "Will update" in detail.threads[0].body
    assert detail.threads[1].resolved is True

    logs = await host.check_logs(str(tmp_path), detail)
    assert "Lint (stopped)" in logs and "Cancelled run" in logs and "<b>" not in logs

    # Closed PR matches local 40-char tip against Bitbucket's 12-char commit hash across pages.
    full_sha = "deadbeef1234" + "0" * 28
    old_pr = await host.view_request(str(tmp_path), "old/branch", tip=full_sha)
    assert old_pr is not None and old_pr.number == 9
    assert await host.view_request(str(tmp_path), "old/branch", tip="f" * 40) is None
    assert await host.view_request(str(tmp_path), 999) is None

    # Bool IDs are rejected; non-ASCII numeric strings skip int() and go through branch lookup.
    for bad_ref in (True, False):
        with pytest.raises(HostProblem):
            await host.view_request(str(tmp_path), bad_ref)  # type: ignore[arg-type]
    with pytest.raises(HostProblem):
        read_pull_request({"id": True})
    with pytest.raises(HostProblem):
        read_pull_request({"id": "²"})
    with pytest.raises(HostProblem):
        _read_issue({"id": True})
    with pytest.raises(HostProblem):
        _read_issue({"id": "²"})

    def unicode_branch_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"{_REPO_BASE}/pullrequests"
        assert request.url.params.get("q") == 'source.branch.name="²"'
        return httpx.Response(200, json={"values": []})

    _patch_client(monkeypatch, unicode_branch_handler)
    assert await host.view_request(str(tmp_path), "²") is None

    # Recomputed waits_for clears stale inline checks once /statuses reports success.
    def recompute_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"{_REPO_BASE}/pullrequests/13":
            payload = _pr_payload(
                pr_id=13,
                reviewers=[{"display_name": "Rev"}],
                participants=[],
            )
            payload["statuses"] = [{"key": "ci", "name": "CI", "state": "INPROGRESS"}]
            return httpx.Response(200, json=payload)
        if request.url.path == f"{_REPO_BASE}/pullrequests/13/statuses":
            return httpx.Response(200, json={"values": [{"key": "ci", "name": "CI", "state": "SUCCESSFUL"}]})
        pytest.fail(f"Unexpected request: {request.url}")

    _patch_client(monkeypatch, recompute_handler)
    recomputed = await host.view_request(str(tmp_path), 13)
    assert recomputed is not None and recomputed.failed == 0 and recomputed.waits_for == "review"

    # Page 2+ failure on /statuses raises instead of returning partial check results.
    def partial_status_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"{_REPO_BASE}/pullrequests/14":
            return httpx.Response(200, json=_pr_payload(pr_id=14))
        if request.url.path == f"{_REPO_BASE}/pullrequests/14/statuses":
            if request.url.params.get("page", "1") == "1":
                return httpx.Response(
                    200,
                    json={
                        "values": [{"key": "ci", "name": "CI", "state": "FAILED"}],
                        "next": "https://api.bitbucket.org/2.0/next",
                    },
                )
            return httpx.Response(500, json={"error": {"message": "boom"}})
        pytest.fail(f"Unexpected request: {request.url}")

    _patch_client(monkeypatch, partial_status_handler)
    with pytest.raises(HostProblem):
        await host.view_request(str(tmp_path), 14)

    # Deleted root retains inline location and resolution; out-of-order replies sort chronologically.
    def thread_meta_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"{_REPO_BASE}/pullrequests/15":
            return httpx.Response(200, json=_pr_payload(pr_id=15))
        if request.url.path == f"{_REPO_BASE}/pullrequests/15/statuses":
            return httpx.Response(200, json={"values": []})
        if request.url.path == f"{_REPO_BASE}/pullrequests/15/comments":
            return httpx.Response(
                200,
                json={
                    "values": [
                        {
                            "id": 100,
                            "deleted": True,
                            "content": {"raw": "Hidden deleted text"},
                            "inline": {"path": "app.py", "to": 42, "outdated": False},
                            "resolution": {"user": {"display_name": "Sam"}},
                        },
                        {
                            "id": 101,
                            "parent": {"id": 100},
                            "user": {"display_name": "Alice"},
                            "content": {"raw": "Fixed"},
                            "created_on": "2026-12-26T09:20:00Z",
                        },
                        {
                            "id": 201,
                            "parent": {"id": 200},
                            "user": {"display_name": "Sam"},
                            "content": {"raw": "Second reply"},
                            "created_on": "2026-12-26T09:20:00Z",
                        },
                        {
                            "id": 200,
                            "user": {"display_name": "Bob"},
                            "content": {"raw": "First comment"},
                            "created_on": "2026-12-26T09:10:00Z",
                        },
                    ]
                },
            )
        pytest.fail(f"Unexpected request: {request.url}")

    _patch_client(monkeypatch, thread_meta_handler)
    threaded = await host.view_request(str(tmp_path), 15, include_threads=True)
    assert threaded is not None and threaded.unresolved_comments == 1
    by_tid = {t.id: t for t in threaded.threads}
    assert by_tid["100"].resolved is True
    assert by_tid["100"].path == "app.py" and by_tid["100"].line == 42
    assert by_tid["100"].body == "Fixed"
    assert "Hidden deleted text" not in by_tid["100"].body
    assert by_tid["200"].author == "Bob" and by_tid["200"].comment_id == "200"
    assert by_tid["200"].body == "First comment\n\nSecond reply"
    set_global_source("hosts_trackers", None)


async def test_pr_mutations_and_unsupported_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_token_store(monkeypatch)
    host_keys.keys.save("bitbucket", _TOKEN, "https://bitbucket.org", None)
    host = BitbucketHost(url="https://bitbucket.org", project="team/app")
    current_draft = True
    merge_conflict = False
    recorded: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        recorded.append((request.method, path, body))
        if request.method == "GET" and path == f"{_REPO_BASE}/pullrequests/12":
            return httpx.Response(200, json=_pr_payload(pr_id=12, draft=current_draft))
        if request.method == "GET" and path == f"{_REPO_BASE}/pullrequests/12/statuses":
            return httpx.Response(200, json={"values": []})
        if request.method == "POST" and path == f"{_REPO_BASE}/pullrequests/12/merge":
            if merge_conflict:
                return httpx.Response(409, json={"error": {"message": "conflict"}})
            return httpx.Response(200, json={})
        if request.method == "PUT" and path == f"{_REPO_BASE}/pullrequests/12":
            return httpx.Response(200, json=_pr_payload(pr_id=12, draft=bool(body.get("draft"))))
        if request.method == "POST" and path == f"{_REPO_BASE}/pullrequests/12/decline":
            return httpx.Response(200, json={})
        if request.method == "POST" and path == f"{_REPO_BASE}/pullrequests/12/comments":
            return httpx.Response(201, json={"id": 400})
        pytest.fail(f"Unexpected request: {request.method} {request.url}")

    _patch_client(monkeypatch, handler)

    # Full 40-char local SHA matches Bitbucket's 12-char commit hash in require_head.
    full_head = "a1b2c3d4e5f6" + "0" * 28
    await host.merge_request(str(tmp_path), 12, head_sha=full_head, squash=True)
    assert ("POST", f"{_REPO_BASE}/pullrequests/12/merge", {"merge_strategy": "squash"}) in recorded

    with pytest.raises(HostConflict):
        await host.merge_request(str(tmp_path), 12, head_sha="0" * 40)

    merge_conflict = True
    with pytest.raises(HostConflict):
        await host.merge_request(str(tmp_path), 12, head_sha="a1b2c3d4e5f6")

    await host.set_ready(str(tmp_path), 12, head_sha="a1b2c3d4e5f6")
    assert ("PUT", f"{_REPO_BASE}/pullrequests/12", {"draft": False}) in recorded
    current_draft = False

    await host.close_request(str(tmp_path), 12, head_sha="a1b2c3d4e5f6")
    assert ("POST", f"{_REPO_BASE}/pullrequests/12/decline", None) in recorded

    await host.update_base(str(tmp_path), 12, "release/2.0", head_sha="a1b2c3d4e5f6")
    assert (
        "PUT",
        f"{_REPO_BASE}/pullrequests/12",
        {"destination": {"branch": {"name": "release/2.0"}}},
    ) in recorded

    await host.reply_to_thread(str(tmp_path), 12, "100", "Looks good", head_sha="a1b2c3d4e5f6")
    assert (
        "POST",
        f"{_REPO_BASE}/pullrequests/12/comments",
        {"content": {"raw": "Looks good"}, "parent": {"id": 100}},
    ) in recorded

    with pytest.raises(HostProblem):
        await host.reply_to_thread(str(tmp_path), 12, "100", f"leaked {_TOKEN}", head_sha="a1b2c3d4e5f6")

    before_unsupported = len(recorded)
    with pytest.raises(HostNotSupported):
        await host.reopen_request(str(tmp_path), 12, head_sha="a1b2c3d4e5f6")
    with pytest.raises(HostNotSupported):
        await host.set_auto_merge(str(tmp_path), 12, True, head_sha="a1b2c3d4e5f6")
    with pytest.raises(HostNotSupported):
        await host.set_reviewers(str(tmp_path), 12, ["alice"], head_sha="a1b2c3d4e5f6")
    with pytest.raises(HostNotSupported):
        await host.publish_repo(str(tmp_path), "app")
    assert len(recorded) == before_unsupported
    set_global_source("hosts_trackers", None)


async def test_optional_issues_disabled_and_crud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_token_store(monkeypatch)
    host_keys.keys.save("bitbucket", _TOKEN, "https://bitbucket.org", None)
    host = BitbucketHost(url="https://bitbucket.org", project="team/app")

    # Explicit "issue tracker" 404 message reports issues disabled immediately.
    def disabled_msg_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"message": "This repository does not have an issue tracker"}})

    _patch_client(monkeypatch, disabled_msg_handler)
    with pytest.raises(HostNotSupported, match="Issues aren’t enabled on this Bitbucket repository."):
        await host.list_issues(str(tmp_path))

    # Empty 404 falls back to checking repository `has_issues: false`.
    def disabled_flag_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith(f"{_REPO_BASE}/issues"):
            return httpx.Response(404)
        if request.url.path == _REPO_BASE:
            return httpx.Response(200, json={"has_issues": False})
        pytest.fail(f"Unexpected request: {request.url}")

    _patch_client(monkeypatch, disabled_flag_handler)
    with pytest.raises(HostNotSupported, match="Issues aren’t enabled on this Bitbucket repository."):
        await host.create_issue(str(tmp_path), "Bug report")
    with pytest.raises(HostNotSupported, match="Issues aren’t enabled on this Bitbucket repository."):
        await host.update_issue(str(tmp_path), 42, state="closed")
    with pytest.raises(HostNotSupported, match="Issues aren’t enabled on this Bitbucket repository."):
        await host.link_pr(str(tmp_path), 42, "https://bitbucket.org/team/app/pull-requests/1")

    # Missing issue on an issues-enabled repo stays HostNotFound.
    def missing_issue_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"message": "Issue not found"}})

    _patch_client(monkeypatch, missing_issue_handler)
    with pytest.raises(HostNotFound):
        await host.update_issue(str(tmp_path), 999, state="closed")

    recorded: list[tuple[str, str, Any]] = []

    def crud_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        recorded.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path == f"{_REPO_BASE}/issues":
            q = request.url.params.get("q", "")
            assert 'state = "resolved"' in q and 'title ~ "crash \\"now\\""' in q
            return httpx.Response(200, json={"values": []})
        if request.method == "POST" and request.url.path == f"{_REPO_BASE}/issues":
            return httpx.Response(
                201,
                json={"id": 42, "title": body["title"], "state": "new", "kind": body["kind"], "priority": body["priority"]},
            )
        if request.method == "PUT" and request.url.path == f"{_REPO_BASE}/issues/42":
            return httpx.Response(200, json={"id": 42, "title": "Crash", "state": body["state"], "kind": "bug"})
        pytest.fail(f"Unexpected request: {request.method} {request.url}")

    _patch_client(monkeypatch, crud_handler)
    closed_page = await host.list_issues(str(tmp_path), query='crash "now"', state="closed")
    assert closed_page.issues == [] and closed_page.tracker == "bitbucket"

    created = await host.create_issue(str(tmp_path), "Crash", "Stack trace", labels=["bug", "critical"])
    assert created.number == 42 and created.labels == ["bug", "critical"]
    assert (
        "POST",
        f"{_REPO_BASE}/issues",
        {"title": "Crash", "kind": "bug", "priority": "critical", "content": {"raw": "Stack trace"}},
    ) in recorded

    updated = await host.update_issue(str(tmp_path), 42, state="closed")
    assert updated.state == "closed"

    for bad_labels in (["bug", "frontend"], ["bug", "task"], ["bug", "api"]):
        with pytest.raises(HostNotSupported):
            await host.create_issue(str(tmp_path), "Crash", labels=bad_labels)
    with pytest.raises(HostNotSupported):
        await host.update_issue(str(tmp_path), 42, state="closed", labels=["custom-only"])
    with pytest.raises(HostNotSupported):
        await host.update_issue(str(tmp_path), 42, labels=["bug", "api"])
    with pytest.raises(HostProblem):
        await host.create_issue(str(tmp_path), f"Contains {_TOKEN}")
    with pytest.raises(HostProblem):
        await host.link_pr(str(tmp_path), 42, "http://bitbucket.org/team/app/pull-requests/1")
    set_global_source("hosts_trackers", None)


async def test_redirects_errors_and_timeouts_never_leak_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_token_store(monkeypatch)
    host_keys.keys.save("bitbucket", _TOKEN, "https://bitbucket.org", None)
    host = BitbucketHost(url="https://bitbucket.org", project="team/app")

    _patch_client(
        monkeypatch,
        lambda req: httpx.Response(302, headers={"Location": "https://evil.example.com"}),
    )
    with pytest.raises(HostProblem, match="redirected"):
        await host.list_requests(str(tmp_path))

    _patch_client(
        monkeypatch,
        lambda req: httpx.Response(500, json={"error": {"message": f"boom {_TOKEN}"}}),
    )
    with pytest.raises(HostProblem) as exc_info:
        await host.list_requests(str(tmp_path))
    assert _TOKEN not in str(exc_info.value)

    _patch_client(
        monkeypatch,
        lambda req: (_ for _ in ()).throw(httpx.ReadTimeout(f"timeout {_TOKEN}")),
    )
    with pytest.raises(HostProblem) as timeout_info:
        await host.list_requests(str(tmp_path))
    assert _TOKEN not in str(timeout_info.value)
    assert "timed out" in str(timeout_info.value)

    _patch_client(
        monkeypatch,
        lambda req: (_ for _ in ()).throw(httpx.ConnectError(f"down {_TOKEN}")),
    )
    with pytest.raises(HostProblem) as net_info:
        await host.list_requests(str(tmp_path))
    assert _TOKEN not in str(net_info.value)
    assert "couldn’t reach Bitbucket" in str(net_info.value)
    set_global_source("hosts_trackers", None)


async def test_cloud_branch_open_and_reuse_without_host_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    from hypergravity_server import git_work

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@localhost", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    git("init", "-b", "main")
    git("commit", "--allow-empty", "-m", "base")
    git("checkout", "-b", "fix/retry")
    git("commit", "--allow-empty", "-m", "fix")
    git("remote", "add", "origin", "git@bitbucket.org:team/app.git")
    folder = str(tmp_path)
    _patch_token_store(monkeypatch)
    url = "https://bitbucket.org"
    host_keys.keys.save("bitbucket", _TOKEN, url, "alice")
    push = AsyncMock()
    monkeypatch.setattr(git_work, "push", push)
    created = []

    def reply(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {_TOKEN}"
        assert request.url.host == "api.bitbucket.org"
        if request.url.path == _REPO_BASE:
            return httpx.Response(200, json={"full_name": "team/app"})
        assert request.url.path == _REPO_BASE + "/pullrequests"
        if request.method == "GET":
            assert "fix/retry" in request.url.params["q"]
            return httpx.Response(200, json={"values": [_pr_payload()] if created else []})
        assert request.method == "POST"
        push.assert_awaited_once()
        created.append(json.loads(request.content))
        return httpx.Response(201, json=_pr_payload(draft=True))

    _patch_client(monkeypatch, reply)
    try:
        assert await git_work.takes_pull_requests(folder)
        from hypergravity_server.projects import Project
        from hypergravity_server.work_projects import WorkProjects
        chosen = Project(tracker_kind="bitbucket", tracker_url=url, tracker_account="alice")
        assert (await WorkProjects._host(Mock(), folder, chosen)).signed_in
        status = await host_status(folder, host_url=url, account="alice")
        assert status.signed_in and status.kind == "bitbucket" and not status.cli
        with pytest.raises(HostAuthError):
            await git_work.open_pull_request(folder, "Fix", "Details", draft=False, host_url=url, host_account="bob")
        push.assert_not_awaited()
        for _ in range(2):
            result = await git_work.open_pull_request(folder, "Fix retry loop", "Details", draft=True,
                                                      host_url=url, host_account="alice")
            assert result.number == 12 and result.url.endswith("/pull-requests/12")
        assert created == [{"source": {"branch": {"name": "fix/retry"}}, "destination": {"branch": {"name": "main"}},
                            "title": "Fix retry loop", "description": "Details", "draft": True}]
        git("remote", "set-url", "origin", "ssh://git@bitbucket.example.org/team/app")
        assert not await git_work.takes_pull_requests(folder, host_kind="bitbucket")
        assert await host_for_folder(folder, host_kind="bitbucket") is None
    finally:
        set_global_source("hosts_trackers", None)
