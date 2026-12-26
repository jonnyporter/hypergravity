"""Azure DevOps tracker and PR adapter: az CLI or Keychain PAT, REST v7.1, scrubbing, and taint."""

from __future__ import annotations

import base64
import json
import socket
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from hypergravity_server import git_run, host_keys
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
    host_for_kind,
)
from hypergravity_server.hosts.azure_devops import (
    ADAPTER,
    AZURE_DEVOPS_ID,
    AZURE_DEVOPS_RESOURCE,
    AzureDevOpsHost,
)
from hypergravity_server.work_requests import _pr_taint_source
from tests.test_workers_api import _make_app

_PAT = "ado-pat-secret-value-1234"
_PAT_B64 = base64.b64encode(f":{_PAT}".encode("utf-8")).decode("ascii")
_AZ_TOKEN = "ado-az-bearer-secret-5678"
_ENV_SECRET = "my-test-ado-env-secret-9"
_PROJ_UUID = "11111111-2222-3333-4444-555555555555"
_USER_UUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_REV_UUID = "99999999-8888-7777-6666-555555555555"
_ZERO_GUID = "00000000-0000-0000-0000-000000000000"


def _public_resolver(host: str, port: int) -> list[tuple[Any, ...]]:
    del host
    return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", port))]


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


def _make_repo(tmp_path: Path, remote: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    folder = tmp_path / "repo"
    folder.mkdir()
    _git(folder, "init", "-q")
    (folder / "a.txt").write_text("hello\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "Initial")
    _git(folder, "remote", "add", "origin", remote)
    return folder.resolve()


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


def _pr_payload(pr_id: int = 17, head_sha: str = "sha111", **overrides: Any) -> dict[str, Any]:
    return {
        "pullRequestId": pr_id,
        "status": "active",
        "isDraft": False,
        "mergeStatus": "succeeded",
        "sourceRefName": "refs/heads/hyg/feature",
        "targetRefName": "refs/heads/main",
        "lastMergeSourceCommit": {"commitId": head_sha},
        "title": "Add retry <b>logic</b>\u200b",
        "description": f"Details with <script>bad()</script>{_ENV_SECRET}",
        "createdBy": {"displayName": "Alice Smith"},
        "reviewers": [{"displayName": "Bob", "vote": 0}],
        "creationDate": "2026-12-25T10:00:00Z",
        "repository": {"id": "repo-1", "name": "myrepo", "project": {"id": _PROJ_UUID, "name": "myproj"}},
        "_links": {"web": {"href": f"https://dev.azure.com/myorg/myproj/_git/myrepo/pullrequest/{pr_id}"}},
        **overrides,
    }


def test_discovery_remote_matching_and_for_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert ADAPTERS[AZURE_DEVOPS_ID] is ADAPTER
    assert host_for_kind(AZURE_DEVOPS_ID) is ADAPTER
    assert ADAPTER.supports_issues is True
    assert ADAPTER.supports_pull_requests is True
    assert ADAPTER.auth_kind == "cli"
    assert ADAPTER.cli == "az"
    assert ADAPTER.login_command == "az login"
    assert ADAPTERS["github"].priority < ADAPTERS["gitlab"].priority < ADAPTER.priority

    for valid in (
        "https://dev.azure.com/myorg/myproj/_git/myrepo",
        "https://myorg@dev.azure.com/myorg/my%20proj/_git/my%20repo.git",
        "git@ssh.dev.azure.com:v3/myorg/myproj/myrepo",
        "ssh://git@ssh.dev.azure.com/v3/myorg/myproj/myrepo",
        "https://myorg.visualstudio.com/myproj/_git/myrepo",
        "https://myorg.visualstudio.com/DefaultCollection/myproj/_git/myrepo",
        "git@vs-ssh.visualstudio.com:v3/myorg/myproj/myrepo",
    ):
        assert ADAPTER.matches_remote(valid), valid

    for invalid in (
        "https://github.com/org/repo.git",
        "https://gitlab.com/org/repo.git",
        "https://evilvisualstudio.com/proj/_git/repo",
        "https://evil.example.com/myorg/myproj/_git/myrepo",
        "https://dev.azure.com/myorg/../evil/_git/myrepo",
        "https://dev.azure.com/myorg/my%2fproj/_git/myrepo",
        "https://dev.azure.com/myorg/my%2e%2eproj/_git/myrepo",
    ):
        assert not ADAPTER.matches_remote(invalid), invalid

    assert ADAPTER.for_project(None, None) is ADAPTER
    bound = ADAPTER.for_project("https://dev.azure.com/myorg", "myorg/myproj")
    assert bound is not ADAPTER
    assert ADAPTER._project is None and ADAPTER._path_prefix == ""
    assert bound._origin_url == "https://dev.azure.com"
    assert bound._path_prefix == "/myorg"
    assert bound._project == "myproj"
    assert bound.for_project("https://dev.azure.com/myorg", "myorg/myproj") is bound

    rebound = bound.for_project(None, "otherorg/otherproj")
    assert rebound._path_prefix == "/otherorg" and rebound._project == "otherproj"

    tfs = ADAPTER.for_project("https://ado.example.com/tfs", "DefaultCollection/Core/Repo")
    assert tfs._origin_url == "https://ado.example.com"
    assert tfs._path_prefix == "/tfs/DefaultCollection"
    assert tfs._project == "Core" and tfs._repo == "Repo"

    vsts = ADAPTER.for_project("https://myorg.visualstudio.com", "Core")
    assert vsts._origin_url == "https://myorg.visualstudio.com"
    assert vsts._path_prefix == "" and vsts._project == "Core"

    spaced = ADAPTER.for_project("https://dev.azure.com", "my org/my proj")
    assert spaced._origin_url == "https://dev.azure.com"
    assert spaced._path_prefix == "/my%20org" and spaced._project == "my proj"
    spaced_url = AzureDevOpsHost(url="https://dev.azure.com/my%20org", project="my proj")
    assert spaced_url._path_prefix == "/my%20org" and spaced_url._project == "my proj"
    spaced_rebound = spaced.for_project(None, "other proj")
    assert spaced_rebound._path_prefix == "/my%20org" and spaced_rebound._project == "other proj"

    for bad_url, bad_proj in (
        ("http://dev.azure.com", "org/proj"),
        ("https://user:pass@dev.azure.com", "org/proj"),
        ("https://dev.azure.com?x=1", "org/proj"),
        ("https://dev.azure.com/my%20org#frag", "proj"),
        ("https://dev.azure.com/my%2f", "proj"),
        ("https://dev.azure.com", "onlyproj"),
        ("https://dev.azure.com", "org/../proj"),
        ("https://dev.azure.com", "a/b/c/d"),
    ):
        with pytest.raises(HostProblem):
            ADAPTER.for_project(bad_url, bad_proj)

    repo = _make_repo(tmp_path, "https://dev.azure.com/myorg/myproj/_git/myrepo", monkeypatch)
    import asyncio

    assert asyncio.run(host_for_folder(str(repo))) is ADAPTER


async def test_auth_status_keychain_scoping_and_az_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_keychain(monkeypatch)
    monkeypatch.setattr(host_keys, "get_config_path", lambda: tmp_path / "config.json")
    try:
        # Neither az nor Keychain token available.
        monkeypatch.setattr("hypergravity_server.hosts.azure_devops.cli_installed", AsyncMock(return_value=False))
        host = AzureDevOpsHost(url="https://dev.azure.com", project="myorg/myproj", resolver=_public_resolver)
        st = await host.status(str(tmp_path))
        assert not st.installed and not st.signed_in

        # az installed but signed out.
        monkeypatch.setattr("hypergravity_server.hosts.azure_devops.cli_installed", AsyncMock(return_value=True))
        monkeypatch.setattr(git_run, "run", AsyncMock(return_value=(1, "", "Please run az login")))
        st = await host.status(str(tmp_path))
        assert st.installed and not st.signed_in

        # az signed in, account match and mismatch.
        monkeypatch.setattr(
            git_run,
            "run",
            AsyncMock(return_value=(0, json.dumps({"user": {"name": "Alice@Example.com"}}), "")),
        )
        st_ok = await host.status(str(tmp_path), account="alice@example.com")
        assert st_ok.signed_in and st_ok.account == "Alice@Example.com"
        st_bad = await host.status(str(tmp_path), account="bob@example.com")
        assert not st_bad.signed_in and st_bad.account is None

        # Scoped Keychain token matches only its origin and account.
        host_keys.keys.save(AZURE_DEVOPS_ID, _PAT, "https://dev.azure.com/myorg", "alice@example.com")
        monkeypatch.setattr("hypergravity_server.hosts.azure_devops.cli_installed", AsyncMock(return_value=False))
        st_pat = await host.status(str(tmp_path), account="alice@example.com")
        assert st_pat.signed_in and st_pat.account == "alice@example.com"
        st_other_acct = await host.status(str(tmp_path), account="bob@example.com")
        assert not st_other_acct.signed_in

        other_origin = AzureDevOpsHost(url="https://other.visualstudio.com", project="proj", resolver=_public_resolver)
        assert not (await other_origin.status(str(tmp_path), account="alice@example.com")).signed_in

        # Verify az get-access-token is used when no matching Keychain token exists.
        seen_headers: list[str] = []
        seen_cmds: list[list[str]] = []

        async def fake_run(argv: list[str], _folder: str | Path, **_kw: Any) -> tuple[int, str, str]:
            seen_cmds.append(list(argv))
            if argv[:3] == ["az", "account", "show"]:
                return 0, json.dumps({"user": {"name": "alice@example.com"}}), ""
            if argv[:3] == ["az", "account", "get-access-token"]:
                assert AZURE_DEVOPS_RESOURCE in argv
                return 0, json.dumps({"accessToken": _AZ_TOKEN}), ""
            return 1, "", "unexpected"

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append(request.headers.get("authorization", ""))
            return httpx.Response(200, json={"workItems": []})

        monkeypatch.setattr("hypergravity_server.hosts.azure_devops.cli_installed", AsyncMock(return_value=True))
        monkeypatch.setattr(git_run, "run", fake_run)
        other = AzureDevOpsHost(
            url="https://other.visualstudio.com",
            project="proj",
            transport=httpx.MockTransport(handler),
            resolver=_public_resolver,
        )
        page = await other.list_issues(str(tmp_path))
        assert page.issues == []
        assert seen_headers == [f"Bearer {_AZ_TOKEN}"]
        assert any(cmd[:3] == ["az", "account", "get-access-token"] for cmd in seen_cmds)
        global_vals = get_global_values()
        assert global_vals is not None and _AZ_TOKEN not in global_vals.out_of(f"leak {_AZ_TOKEN}")

        # Locked Keychain surfaces LOCKED error when az cannot sign in.
        host_keys.keys.unavailable.add(AZURE_DEVOPS_ID)
        monkeypatch.setattr("hypergravity_server.hosts.azure_devops.cli_installed", AsyncMock(return_value=False))
        with pytest.raises(HostProblem, match="Keychain"):
            await other.list_issues(str(tmp_path))
        monkeypatch.setattr("hypergravity_server.hosts.azure_devops.cli_installed", AsyncMock(return_value=True))
        monkeypatch.setattr(git_run, "run", AsyncMock(return_value=(1, "", "not logged in")))
        with pytest.raises(HostProblem, match="Keychain"):
            await other.list_issues(str(tmp_path))
    finally:
        set_global_source("hosts_trackers", None)


async def test_work_items_crud_wiql_scrubbing_and_link_pr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_keychain(monkeypatch)
    monkeypatch.setattr(host_keys, "get_config_path", lambda: tmp_path / "config.json")
    host_keys.keys.save(AZURE_DEVOPS_ID, _PAT, "https://dev.azure.com", None)
    (tmp_path / ".env").write_text(f"API_KEY={_ENV_SECRET}\n")

    seen: list[tuple[str, str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((
            request.method,
            request.url.path,
            request.headers.get("authorization", ""),
            json.loads(request.content.decode("utf-8")) if request.content else None,
        ))
        path = request.url.path
        if request.method == "POST" and path.endswith("/_apis/wit/wiql"):
            return httpx.Response(200, json={"workItems": [{"id": 42}, {"id": 41}]})
        if request.method == "POST" and path.endswith("/_apis/wit/workitemsbatch"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": 41,
                            "fields": {
                                "System.Title": "Second item",
                                "System.State": "Done",
                                "System.Tags": "old",
                            },
                        },
                        {
                            "id": 42,
                            "fields": {
                                "System.Title": "Fix <b>login</b>\u200b retry",
                                "System.State": "Active",
                                "System.Description": (
                                    f"<script>evil()</script><p>Key {_ENV_SECRET[:6]}<span>{_ENV_SECRET[6:]}</span>"
                                    f" and {_PAT}</p>"
                                ),
                                "System.Tags": "bug; auth; ",
                                "System.CreatedBy": {"displayName": "Alice"},
                                "System.ChangedDate": "2026-12-25T12:00:00Z",
                            },
                            "_links": {"html": {"href": f"https://dev.azure.com/myorg/myproj/_workitems/edit/42?k={_PAT}"}},
                        },
                    ]
                },
            )
        if request.method == "POST" and path.endswith("/_apis/wit/workitems/$Task"):
            assert request.headers.get("content-type", "").startswith("application/json-patch+json")
            return httpx.Response(
                200,
                json={"id": 99, "fields": {"System.Title": "New task", "System.State": "New", "System.Tags": "p1; api"}},
            )
        if request.method == "GET" and path.endswith("/_apis/wit/workitems/42"):
            return httpx.Response(
                200,
                json={"id": 42, "fields": {"System.WorkItemType": "Task", "System.Tags": "bug"}},
            )
        if request.method == "GET" and unquote(path).endswith("/_apis/wit/workitemtypes/Task/states"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"name": "To Do", "category": "Proposed"},
                        {"name": "Doing", "category": "InProgress"},
                        {"name": "Done", "category": "Completed"},
                    ]
                },
            )
        if request.method == "PATCH" and path.endswith("/_apis/wit/workitems/42"):
            assert request.headers.get("content-type", "").startswith("application/json-patch+json")
            ops = json.loads(request.content.decode("utf-8"))
            state_op = next((o["value"] for o in ops if o["path"] == "/fields/System.State"), "Done")
            tags_op = next((o for o in ops if o["path"] == "/fields/System.Tags"), None)
            tags_val = "" if (tags_op is None or tags_op["op"] == "remove") else tags_op["value"]
            return httpx.Response(
                200,
                json={"id": 42, "fields": {"System.Title": "Fix login retry", "System.State": state_op, "System.Tags": tags_val}},
            )
        if request.method == "POST" and path.endswith("/_apis/wit/workitems/42/comments"):
            return httpx.Response(200, json={"id": 1})
        return httpx.Response(404, json={"message": "not found"})

    ado = AzureDevOpsHost(
        url="https://dev.azure.com/myorg",
        project="myorg/myproj",
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
    )
    try:
        page = await ado.list_issues(str(tmp_path), query="O'Reilly", state="open", page=1, page_size=1)
        assert page.tracker == AZURE_DEVOPS_ID
        assert page.has_more is True
        assert [i.number for i in page.issues] == [42]
        issue = page.issues[0]
        assert issue.title == "Fix login retry"
        assert issue.state == "open"
        assert issue.labels == ["bug", "auth"]
        assert issue.author == "Alice"
        assert issue.url == ""
        assert all(s not in issue.body_excerpt for s in ("<script>", "evil()", _ENV_SECRET, _PAT, "\u200b"))
        assert seen[0][2] == f"Basic {_PAT_B64}"
        assert "O''Reilly" in seen[0][3]["query"]
        assert "NOT IN ('Closed', 'Done', 'Resolved', 'Removed')" in seen[0][3]["query"]

        # Reject newlines and secrets in search query.
        with pytest.raises(HostProblem):
            await ado.list_issues(str(tmp_path), query="bad\nquery")
        with pytest.raises(HostProblem):
            await ado.list_issues(str(tmp_path), query=_ENV_SECRET)

        created = await ado.create_issue(str(tmp_path), "New task", body="Body text", labels=["p1", "api"])
        assert created.number == 99 and created.labels == ["p1", "api"]
        with pytest.raises(HostProblem):
            await ado.create_issue(str(tmp_path), "Bad label", labels=["a;b"])
        with pytest.raises(HostProblem):
            await ado.create_issue(str(tmp_path), f"Leak {_PAT}")

        updated = await ado.update_issue(str(tmp_path), 42, state="closed", labels=[])
        assert updated.state == "closed" and updated.labels == []
        patch_ops = [body for method, path, _, body in seen if method == "PATCH" and path.endswith("/42")]
        assert {"op": "replace", "path": "/fields/System.State", "value": "Done"} in patch_ops[0]
        assert {"op": "remove", "path": "/fields/System.Tags"} in patch_ops[0]

        reopened = await ado.update_issue(str(tmp_path), 42, state="open", labels=["triage"])
        assert reopened.state == "open" and reopened.labels == ["triage"]
        patch_ops = [body for method, path, _, body in seen if method == "PATCH" and path.endswith("/42")]
        assert {"op": "replace", "path": "/fields/System.State", "value": "To Do"} in patch_ops[1]
        assert {"op": "add", "path": "/fields/System.Tags", "value": "triage"} in patch_ops[1]

        await ado.link_pr(str(tmp_path), 42, "https://github.com/org/repo/pull/12")
        await ado.link_pr(str(tmp_path), 42, "https://dev.azure.com/myorg/myproj/_git/myrepo/pullrequest/7")
        await ado.link_pr(str(tmp_path), 42, "https://dev.azure.com/myorg/my%20proj/_git/my%20repo/pullrequest/7")
        for bad_url in (
            "http://github.com/org/repo/pull/12",
            "https://github.com/org/repo/pull/12?token=abc",
            "https://user:pass@github.com/org/repo/pull/12",
            "https://github.com/org/../repo/pull/12",
            "https://dev.azure.com/myorg/my%20proj/_git/my%2e%2e/pullrequest/7",
            "https://dev.azure.com/myorg/my%2fproj/_git/repo/pullrequest/7",
        ):
            with pytest.raises(HostProblem):
                await ado.link_pr(str(tmp_path), 42, bad_url)
    finally:
        set_global_source("hosts_trackers", None)


async def test_prs_threads_policies_logs_and_mutations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_keychain(monkeypatch)
    monkeypatch.setattr(host_keys, "get_config_path", lambda: tmp_path / "config.json")
    host_keys.keys.save(AZURE_DEVOPS_ID, _PAT, "https://dev.azure.com", None)
    repo = _make_repo(tmp_path, "https://dev.azure.com/myorg/myproj/_git/myrepo", monkeypatch)
    (repo / ".env").write_text(f"API_KEY={_ENV_SECRET}\n")

    seen: list[tuple[str, str, dict[str, list[str]], Any]] = []
    mode: dict[str, Any] = {"status_override": 0, "conflict": False, "queued_policy": False, "approved_reviewer": False}
    alice_uuid = "22222222-3333-4444-5555-666666666666"

    def current_pr(pr_id: int = 17, head_sha: str = "sha111") -> dict[str, Any]:
        reviewers = (
            [{"id": alice_uuid, "displayName": "Alice", "vote": 10}]
            if mode["approved_reviewer"]
            else [{"displayName": "Bob", "vote": 0}]
        )
        return _pr_payload(pr_id, head_sha, reviewers=reviewers)

    def handler(request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        query = parse_qs(request.url.query.decode("utf-8"))
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        seen.append((request.method, path, query, body))
        if mode["status_override"]:
            return httpx.Response(mode["status_override"], json={"message": f"Denied {_PAT} {_PAT_B64}"})
        if request.method == "GET" and path.endswith("/_apis/connectionData"):
            return httpx.Response(200, json={"authenticatedUser": {"id": _USER_UUID}})
        if request.method == "GET" and path.endswith("/pullRequests/17"):
            return httpx.Response(200, json=current_pr(17, "sha111"))
        if request.method == "GET" and path.endswith("/pullRequests/404"):
            return httpx.Response(404, json={"message": "Not found"})
        if request.method == "GET" and path.endswith("/pullRequests"):
            status_filter = query.get("searchCriteria.status", [""])[0]
            if query.get("searchCriteria.sourceRefName") == ["refs/heads/hyg/feature"]:
                return httpx.Response(200, json={"value": [current_pr(17, "sha111")] if status_filter == "active" else []})
            return httpx.Response(200, json={"value": [current_pr(17, "sha111"), current_pr(18, "sha222")]})
        if request.method == "GET" and path.endswith("/pullRequests/17/threads"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"id": 1, "status": "active", "comments": [{"id": 1, "commentType": "system", "content": "Voted 10"}]},
                        {"id": 2, "isDeleted": True, "status": "active", "comments": [{"id": 2, "content": "Gone"}]},
                        {
                            "id": 10,
                            "status": "fixed",
                            "comments": [{"id": 101, "commentType": "text", "author": {"displayName": "Bob"}, "content": "Fixed"}],
                        },
                        {
                            "id": 11,
                            "status": "active",
                            "threadContext": {"filePath": "/src/app.py", "rightFileStart": {"line": 22}},
                            "comments": [
                                {
                                    "id": 102,
                                    "commentType": "text",
                                    "author": {"displayName": "Carol"},
                                    "content": f"Check <i>this</i> {_ENV_SECRET}",
                                    "publishedDate": "2026-12-25T11:00:00Z",
                                }
                            ],
                        },
                    ]
                },
            )
        if request.method == "GET" and path.endswith("/_apis/policy/evaluations"):
            policies: list[dict[str, Any]] = [
                {
                    "status": "rejected",
                    "configuration": {"isEnabled": True, "isBlocking": True, "type": {"displayName": "Build"}, "settings": {"displayName": "CI Build"}},
                    "context": {"buildId": 777, "buildDefinitionName": "main-ci"},
                },
                {
                    "status": "approved",
                    "configuration": {"isEnabled": True, "type": {"displayName": "Min reviewers"}},
                },
                {
                    "status": "queued",
                    "configuration": {"isEnabled": False, "type": {"displayName": "Disabled"}},
                },
            ]
            if mode["queued_policy"]:
                policies.append(
                    {
                        "status": "queued",
                        "configuration": {"isEnabled": True, "type": {"displayName": "Build"}, "settings": {"displayName": "Lint"}},
                    }
                )
            return httpx.Response(200, json={"value": policies})
        if request.method == "GET" and path.endswith("/_apis/build/builds/777/timeline"):
            return httpx.Response(
                200,
                json={
                    "records": [
                        {
                            "result": "failed",
                            "issues": [{"message": f"pytest failed with {_PAT}"}],
                            "log": {"id": 9},
                        }
                    ]
                },
            )
        if request.method == "GET" and path.endswith("/_apis/build/builds/777/logs/9"):
            return httpx.Response(200, text=f"AssertionError {_ENV_SECRET}\nAuth {_PAT_B64}\nFAIL test_x")
        if request.method == "PATCH" and path.endswith("/pullRequests/17"):
            if mode["conflict"]:
                return httpx.Response(409, json={"message": "commit moved"})
            return httpx.Response(200, json=_pr_payload(17, "sha111"))
        if request.method == "POST" and path.endswith("/pullRequests/17/threads/11/comments"):
            return httpx.Response(200, json={"id": 200})
        if request.method == "PUT" and f"/pullRequests/17/reviewers/{_REV_UUID}" in path:
            return httpx.Response(200, json={"id": _REV_UUID, "vote": 0})
        if request.method == "POST" and path.endswith("/_apis/git/repositories"):
            return httpx.Response(201, json={"webUrl": "https://dev.azure.com/myorg/myproj/_git/newrepo"})
        return httpx.Response(404, json={"message": "unknown"})

    ado = AzureDevOpsHost(transport=httpx.MockTransport(handler), resolver=_public_resolver)
    try:
        # Branch lookup, policies, threads, scrubbing, and taint label.
        detail = await ado.view_request(str(repo), "hyg/feature", include_threads=True)
        assert detail is not None and detail.number == 17
        assert detail.host is None
        assert detail.head == "hyg/feature" and detail.base == "main"
        assert detail.title == "Add retry logic"
        assert _ENV_SECRET not in detail.body and "<script>" not in detail.body
        assert detail.failed == 1
        assert [c.name for c in detail.checks] == ["CI Build", "Min reviewers"]
        assert detail.checks[0].run_id == "777" and detail.checks[0].state == "failed"
        assert detail.checks[1].state == "passed"
        assert len(detail.threads) == 2
        assert detail.unresolved_comments == 1
        assert detail.threads[1].path == "src/app.py" and detail.threads[1].line == 22
        assert _ENV_SECRET not in detail.threads[1].body and "<i>" not in detail.threads[1].body
        assert detail.waits_for == "review"
        assert _pr_taint_source(detail, ado.name) == "Azure DevOps PR #17"

        assert await ado.view_request(str(repo), 404) is None

        # Background polling (include_threads=False) still fetches policy evaluations.
        mode["queued_policy"] = True
        polled = await ado.view_request(str(repo), 17, include_threads=False)
        mode["queued_policy"] = False
        assert polled is not None and polled.threads == []
        assert polled.failed == 1 and polled.waits_for == "checks"
        assert [c.name for c in polled.checks] == ["CI Build", "Min reviewers", "Lint"]

        logs = await ado.check_logs(str(repo), detail)
        assert "FAIL test_x" in logs
        assert all(s not in logs for s in (_PAT, _PAT_B64, _ENV_SECRET))

        # list_requests with mine / review filters connectionData user ID.
        mine = await ado.list_requests(str(repo), view="mine", page=1, page_size=1)
        assert mine.has_more is True and len(mine.requests) == 1
        assert seen[-1][2]["searchCriteria.creatorId"] == [_USER_UUID]

        review = await ado.list_requests(str(repo), view="review", page=1, page_size=2)
        assert review.has_more is False
        assert seen[-1][2]["searchCriteria.reviewerId"] == [_USER_UUID]

        # Mutations enforce head_sha and map payloads accurately.
        with pytest.raises(HostConflict):
            await ado.merge_request(str(repo), 17, head_sha="stale")
        await ado.merge_request(str(repo), 17, head_sha="sha111", squash=True)
        assert seen[-1][3]["completionOptions"]["mergeStrategy"] == "squash"
        mode["conflict"] = True
        with pytest.raises(HostConflict):
            await ado.merge_request(str(repo), 17, head_sha="sha111")
        mode["conflict"] = False

        before_ready = len(seen)
        await ado.set_ready(str(repo), 17, head_sha="sha111")
        assert seen[-1][3] == {"isDraft": False}
        assert not any(p.endswith("/_apis/policy/evaluations") for _, p, _, _ in seen[before_ready:])
        await ado.close_request(str(repo), 17, head_sha="sha111")
        assert seen[-1][3] == {"status": "abandoned"}
        await ado.reopen_request(str(repo), 17, head_sha="sha111")
        assert seen[-1][3] == {"status": "active"}
        await ado.set_auto_merge(str(repo), 17, True, head_sha="sha111", squash=False)
        assert seen[-1][3]["autoCompleteSetBy"] == {"id": _USER_UUID}
        await ado.set_auto_merge(str(repo), 17, False, head_sha="sha111")
        assert seen[-1][3] == {"autoCompleteSetBy": {"id": _ZERO_GUID}}
        await ado.reply_to_thread(str(repo), 17, "11", "Looks good", head_sha="sha111")
        assert seen[-1][3] == {"content": "Looks good", "commentType": 1}
        with pytest.raises(HostProblem):
            await ado.reply_to_thread(str(repo), 17, "11", _ENV_SECRET, head_sha="sha111")

        # Existing reviewer votes are preserved and non-UUID IDs are refused.
        mode["approved_reviewer"] = True
        before_rev = len(seen)
        await ado.set_reviewers(str(repo), 17, [alice_uuid, _REV_UUID], head_sha="sha111")
        rev_puts = [p for m, p, _, _ in seen[before_rev:] if m == "PUT"]
        assert len(rev_puts) == 1 and _REV_UUID in rev_puts[0] and alice_uuid not in rev_puts[0]
        mode["approved_reviewer"] = False
        with pytest.raises(HostProblem):
            await ado.set_reviewers(str(repo), 17, ["alice@example.com"], head_sha="sha111")

        await ado.update_base(str(repo), 17, "release/v2", head_sha="sha111")
        assert seen[-1][3] == {"targetRefName": "refs/heads/release/v2"}

        for vis in ("public", "private"):
            with pytest.raises(HostNotSupported):
                await ado.publish_repo(str(repo), "newrepo", visibility=vis)

        # 203, 302 (never followed), and 401 all fail with HostAuthError.
        for code in (203, 302, 401):
            mode["status_override"] = code
            with pytest.raises(HostAuthError):
                await ado.list_issues(str(repo))
        mode["status_override"] = 500
        with pytest.raises(HostProblem) as exc:
            await ado.list_issues(str(repo))
        assert _PAT not in str(exc.value) and _PAT_B64 not in str(exc.value)
        mode["status_override"] = 0

        # Non-redirected HTML 200 raises HostAuthError; 404 raises HostNotFound.
        html_host = AzureDevOpsHost(
            url="https://dev.azure.com/myorg",
            project="myorg/myproj",
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="<html>Sign in</html>", headers={"content-type": "text/html"})),
            resolver=_public_resolver,
        )
        with pytest.raises(HostAuthError):
            await html_host.list_issues(str(repo))
        signin_redirect = AzureDevOpsHost(
            url="https://dev.azure.com/myorg",
            project="myorg/myproj",
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(302, headers={"location": "https://spsprodsbr1.vssps.visualstudio.com/_signin"})
            ),
            resolver=_public_resolver,
        )
        with pytest.raises(HostAuthError):
            await signin_redirect.list_issues(str(repo))
        other_redirect = AzureDevOpsHost(
            url="https://dev.azure.com/myorg",
            project="myorg/myproj",
            transport=httpx.MockTransport(lambda _r: httpx.Response(302, headers={"location": f"https://other.example/{_PAT}"})),
            resolver=_public_resolver,
        )
        with pytest.raises(HostProblem) as redir_exc:
            await other_redirect.list_issues(str(repo))
        assert not isinstance(redir_exc.value, HostAuthError) and _PAT not in str(redir_exc.value)
        private_host = AzureDevOpsHost(
            url="https://dev.azure.com/myorg",
            project="myorg/myproj",
            transport=httpx.MockTransport(lambda _r: pytest.fail("must not connect to private IP")),
            resolver=lambda _h, port: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))],
        )
        with pytest.raises(HostProblem):
            await private_host.list_issues(str(repo))
        missing_host = AzureDevOpsHost(
            url="https://dev.azure.com/myorg",
            project="myorg/myproj",
            transport=httpx.MockTransport(lambda _r: httpx.Response(404, json={"message": f"missing {_PAT}"})),
            resolver=_public_resolver,
        )
        with pytest.raises(HostNotFound) as missing_exc:
            await missing_host.update_issue(str(repo), 999, state="closed")
        assert _PAT not in str(missing_exc.value)
    finally:
        set_global_source("hosts_trackers", None)


def test_app_routes_origin_wipe_explicit_link_and_taint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved, _ = _patch_keychain(monkeypatch)
    monkeypatch.setattr(host_keys, "get_config_path", lambda: tmp_path / "config.json")
    (tmp_path / ".env").write_text(f"API_KEY={_ENV_SECRET}\n")
    calls: list[tuple[str, str]] = []
    mode = {"error": ""}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if mode["error"]:
            return httpx.Response(500, json={"message": mode["error"]})
        if request.url.path.endswith("/_apis/wit/wiql"):
            return httpx.Response(200, json={"workItems": [{"id": 42}]})
        if request.url.path.endswith("/_apis/wit/workitemsbatch"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": 42,
                            "fields": {
                                "System.Title": "<b>Fix</b>\u200b retry",
                                "System.State": "Active",
                                "System.Description": f"<script>x()</script>{_ENV_SECRET} {_PAT}",
                                "System.Tags": "backend",
                            },
                            "_links": {"html": {"href": "https://x:pass@dev.azure.com/42"}},
                        }
                    ]
                },
            )
        if request.url.path.endswith("/_apis/wit/workitems/42/comments"):
            return httpx.Response(200, json={"id": 5})
        return httpx.Response(404, json={"message": "not found"})

    ado = AzureDevOpsHost(transport=httpx.MockTransport(handler), resolver=_public_resolver)
    monkeypatch.setitem(ADAPTERS, AZURE_DEVOPS_ID, ado)
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    try:
        with TestClient(app, headers=headers) as mac:
            hosts = mac.get("/api/hosts").json()["hosts"]
            entry = next(h for h in hosts if h["id"] == AZURE_DEVOPS_ID)
            assert entry["supports_issues"] and entry["supports_pull_requests"]
            assert entry["sign_in_command"] == "az login"

            binding = {
                "host_kind": "github",
                "tracker_kind": AZURE_DEVOPS_ID,
                "tracker_url": "https://dev.azure.com/myorg",
                "tracker_project": "myorg/myproj",
            }
            assert mac.patch("/api/project", params={"path": str(tmp_path)}, json=binding).status_code == 200

            saved_resp = mac.post(
                f"/api/hosts/{AZURE_DEVOPS_ID}/token",
                json={"token": _PAT, "url": "https://dev.azure.com/myorg"},
            )
            assert saved_resp.status_code == 200
            assert saved_resp.headers["Cache-Control"] == "no-store"
            assert _PAT not in saved_resp.text + mac.get("/api/hosts").text

            issues_resp = mac.get("/api/project/issues", params={"path": str(tmp_path), "tracker": AZURE_DEVOPS_ID})
            assert issues_resp.status_code == 200, issues_resp.text
            assert issues_resp.json()["tracker"] == AZURE_DEVOPS_ID
            assert all(s not in issues_resp.text for s in ("<b>", "<script>", "\u200b", _ENV_SECRET, _PAT, "pass@"))

            # Attaching a work item taints the session without posting anything back.
            before_link = len(calls)
            created = mac.post(
                "/api/sessions",
                json={
                    "workspace_path": str(tmp_path),
                    "tracker": AZURE_DEVOPS_ID,
                    "issue_number": 42,
                    "model_id": "local",
                },
            )
            assert created.status_code == 200, created.text
            assert "Azure DevOps issue #42" in app.state.work.tainted_by(created.json()["id"])
            assert len(calls) == before_link

            # Explicit link-pr posts the URL back to the work item.
            pr_url = "https://github.com/org/repo/pull/5"
            linked = mac.post(
                "/api/project/issues/42/link-pr",
                json={"path": str(tmp_path), "tracker": AZURE_DEVOPS_ID, "pr_url": pr_url},
            )
            assert linked.status_code == 200 and linked.json()["linked"] is True
            assert calls[-1] == ("POST", "/myorg/myproj/_apis/wit/workitems/42/comments")

            # Server errors never leak PAT, Basic header, or .env secret.
            mode["error"] = f"boom {_PAT} {_PAT_B64} {_ENV_SECRET}"
            failed = mac.get("/api/project/issues", params={"path": str(tmp_path), "tracker": AZURE_DEVOPS_ID})
            assert failed.status_code == 409
            assert all(s not in failed.text for s in (_PAT, _PAT_B64, _ENV_SECRET))

            # Origin change wipes the stored Keychain token.
            assert saved
            changed = mac.patch(
                "/api/project",
                params={"path": str(tmp_path)},
                json={"tracker_url": "https://other.visualstudio.com"},
            )
            assert changed.status_code == 200 and not saved
    finally:
        set_global_source("hosts_trackers", None)


async def test_log_tails_script_tags_scrum_states_short_pat_and_publish_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypergravity_server.hosts.base import MAX_LOG_CHARS, PullRequestDetail, CheckItem, refuse_host_secrets

    _patch_keychain(monkeypatch)
    monkeypatch.setattr(host_keys, "get_config_path", lambda: tmp_path / "config.json")
    short_pat = "abcd1234"
    short_b64 = base64.b64encode(f":{short_pat}".encode("utf-8")).decode("ascii")
    host_keys.keys.save(AZURE_DEVOPS_ID, short_pat, "https://dev.azure.com", None)
    repo = _make_repo(tmp_path, "https://dev.azure.com/myorg/myproj/_git/myrepo", monkeypatch)
    (repo / ".env").write_text(f"API_KEY={_ENV_SECRET}\n")
    patch_calls: list[list[dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path)
        if request.method == "GET" and path.endswith("/_apis/build/builds/888/timeline"):
            return httpx.Response(
                200,
                json={
                    "records": [
                        {
                            "result": "failed",
                            "issues": [{"message": "failed parsing <script> block"}],
                            "log": {"id": 12},
                        }
                    ]
                },
            )
        if request.method == "GET" and path.endswith("/_apis/build/builds/888/logs/12"):
            filler = "\n".join(f"step line {i} ok" for i in range(600))
            return httpx.Response(
                200,
                text=f'{filler}\nassert "<style>" in html\nsecret {short_b64} {_ENV_SECRET}\nFAIL test_real_bug',
            )
        if request.method == "GET" and path.endswith("/_apis/wit/workitems/55"):
            return httpx.Response(200, json={"id": 55, "fields": {"System.WorkItemType": "Product Backlog Item"}})
        if request.method == "GET" and path.endswith("/_apis/wit/workitemtypes/Product Backlog Item/states"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"name": "New", "category": "Proposed"},
                        {"name": "Committed", "category": "InProgress"},
                        {"name": "Done", "category": "Completed"},
                    ]
                },
            )
        if request.method == "PATCH" and path.endswith("/_apis/wit/workitems/55"):
            ops = json.loads(request.content.decode("utf-8"))
            patch_calls.append(ops)
            state_val = next((o["value"] for o in ops if o["path"] == "/fields/System.State"), "New")
            return httpx.Response(200, json={"id": 55, "fields": {"System.Title": "PBI", "System.State": state_val}})
        return httpx.Response(404, json={"message": "not found"})

    ado = AzureDevOpsHost(transport=httpx.MockTransport(handler), resolver=_public_resolver)
    monkeypatch.setitem(ADAPTERS, AZURE_DEVOPS_ID, ado)
    app, cfg = _make_app(tmp_path)
    try:
        detail = PullRequestDetail(
            number=17,
            url="https://dev.azure.com/myorg/myproj/_git/myrepo/pullrequest/17",
            checks=[CheckItem(name="CI", workflow="Build", state="failed", conclusion="rejected", run_id="888")],
        )
        logs = await ado.check_logs(str(repo), detail)
        assert "failed parsing <script> block" in logs
        assert 'assert "<style>" in html' in logs
        assert "FAIL test_real_bug" in logs
        assert len(logs) <= MAX_LOG_CHARS
        assert all(s not in logs for s in (short_pat, short_b64, _ENV_SECRET))

        # Base64 Basic credential is indexed in global Values (whole, URL-encoded, and truncated when > _BEGINNING).
        from urllib.parse import quote as url_quote

        from hypergravity_server.hosts.azure_devops import _pat_header

        global_vals = get_global_values()
        assert global_vals is not None and short_b64 not in global_vals.out_of(short_b64)
        with pytest.raises(HostProblem):
            refuse_host_secrets(f"Basic {short_b64}", what="pull request", where="reply")
        padded_pat = "abcd123456"
        padded_b64 = _pat_header(padded_pat).secrets[1]
        assert "=" in padded_b64 and len(padded_b64) > 12
        assert padded_b64[:-1] not in global_vals.out_of(padded_b64[:-1])
        assert url_quote(padded_b64, safe="") not in global_vals.out_of(url_quote(padded_b64, safe=""))

        # Clearing tags when System.Tags is absent sends no PATCH.
        unchanged = await ado.update_issue(str(repo), 55, labels=[])
        assert unchanged.number == 55 and patch_calls == []

        # Scrum states resolve via work item type state categories.
        closed = await ado.update_issue(str(repo), 55, state="closed")
        assert closed.state == "closed"
        assert patch_calls[-1] == [{"op": "replace", "path": "/fields/System.State", "value": "Done"}]
        reopened = await ado.update_issue(str(repo), 55, state="open")
        assert reopened.state == "open"
        assert patch_calls[-1] == [{"op": "replace", "path": "/fields/System.State", "value": "New"}]

        # POST /api/project/publish returns 409 (HostNotSupported), never 500 ResponseValidationError.
        with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}) as mac:
            resp = mac.post(
                "/api/project/publish",
                json={"path": str(repo), "name": "newrepo", "visibility": "private"},
            )
            assert resp.status_code == 409, resp.text
    finally:
        set_global_source("hosts_trackers", None)
