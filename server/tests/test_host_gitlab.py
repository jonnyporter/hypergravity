"""Only explicit actions can save a key or post a link."""

from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from hypergravity_server import host_keys
from hypergravity_server.files.hiding import Values
from hypergravity_server.files.net import get_global_values, set_global_source
from hypergravity_server.hosts import ADAPTERS, HostStatus
from hypergravity_server.hosts.gitlab import GitLabHost
from hypergravity_server.work_requests import WorkRequests
from tests.test_workers_api import _make_app


def test_registry_keys_and_binding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert host_keys.STORE.service == "net.oovra.hypergravity.hosts"
    saved: dict[str, str] = {}
    store = Mock(set=saved.__setitem__, get=saved.get, delete=saved.pop)
    monkeypatch.setattr(host_keys, "STORE", store)
    monkeypatch.setattr(host_keys, "keys", host_keys.HostKeys())
    monkeypatch.setattr("hypergravity_server.host_api.keys", host_keys.keys)
    monkeypatch.setattr("hypergravity_server.main.host_keys", host_keys.keys)
    other = Values()
    other.remember("OTHER", "a-test-webhook")
    set_global_source("test_other", other)
    app, cfg = _make_app(tmp_path)
    headers = {"Authorization": f"Bearer {cfg.token}"}
    secret = "a-test-tracker-key"
    url = "https://gitlab.example.com"
    token = "/api/hosts/gitlab/token"
    login = "/api/hosts/gitlab/sign-in"
    status = AsyncMock(return_value=HostStatus(kind="gitlab", cli="glab", installed=True, signed_in=True))
    monkeypatch.setattr(ADAPTERS["gitlab"], "status", status)
    try:
        with TestClient(app, headers=headers) as mac:
            hosts = mac.get("/api/hosts").json()["hosts"]
            assert {"gitlab", "github", "forgejo"} <= {h["id"] for h in hosts}
            assert mac.post(login).json()["sign_in_command"] == "glab auth login"
            assert mac.get("/api/hosts").json()["hosts"][1]["signed_in"]
            assert mac.delete(login).headers["Cache-Control"] == "no-store"
            for body in ({"token": [secret]}, {"token": secret, "url": "https://user:pass@bad/"}):
                failed = mac.post(token, json=body)
                assert failed.status_code == 422 and secret not in failed.text
            assert not saved
            project = {"path": str(tmp_path)}
            binding = {"host_kind": "github", "tracker_kind": "gitlab", "tracker_url": url}
            response = mac.patch("/api/project", params=project, json=binding)
            assert response.status_code == 200, response.text
            assert all(response.json()[key] == value for key, value in binding.items())
            result = mac.post(token, json={"token": secret, "url": url})
            assert result.json()["has_token"] and result.headers["Cache-Control"] == "no-store"
            assert secret not in result.text + mac.get("/api/hosts").text
            host_keys.keys.load()
            assert host_keys.keys.token("gitlab", url, None) == secret
            assert host_keys.keys.token("gitlab", "https://other.example.com", None) is None
            redacted = get_global_values().out_of(secret + " a-test-webhook")
            assert secret not in redacted and "a-test-webhook" not in redacted
            changed = mac.patch("/api/project", params=project, json={"tracker_url": "https://other.example.com"})
            assert changed.status_code == 200 and not saved
            assert mac.patch("/api/project", params=project, json={"tracker_kind": "fake"}).status_code == 422
            store.set = Mock(side_effect=host_keys.KeychainError(secret))
            failure = mac.post(token, json={"token": secret})
            assert failure.status_code == 503 and secret not in failure.text
        assert secret.encode() not in (tmp_path / "test.db").read_bytes()
    finally:
        set_global_source("test_other", None)


def test_explicit_link_and_clean_issue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, cfg = _make_app(tmp_path)
    gitlab = GitLabHost()
    assert gitlab.matches_remote("git@gitlab.com:group/repo.git")
    monkeypatch.setattr(WorkRequests, "_require_host", AsyncMock(return_value=(gitlab, None)))
    raw = '[{"iid":7,"title":"<b>Fix</b>\u200b it","description":"my-test-project-key","web_url":"https://x:pass@example.com/7"}]'
    run = AsyncMock(return_value=(0, raw, ""))
    monkeypatch.setattr("hypergravity_server.hosts.gitlab.run_host", run)
    (tmp_path / ".env").write_text("API_KEY=my-test-project-key\n")
    with TestClient(app, headers={"Authorization": f"Bearer {cfg.token}"}) as mac:
        path = "/api/project/issues"
        project = {"path": str(tmp_path), "tracker": "gitlab"}
        assert mac.get(path, params=project | {"tracker": "missing"}).status_code == 404
        response = mac.get(path, params=project)
        assert response.status_code == 200, response.text
        assert response.json()["tracker"] == "gitlab"
        assert all(s not in response.text for s in ("<b>", "\u200b", "my-test-project-key", "pass@"))
        url = "https://gitlab.com/group/repo/-/merge_requests/5"
        for bad in (url + "?token=abc", url.replace("https", "http"), "https://a:b@gitlab.com/p/pull/1"):
            assert mac.post(path + "/7/link-pr", json=project | {"pr_url": bad}).status_code == 409
        assert run.await_count == 1
        new = mac.post("/api/sessions", json={
            "workspace_path": str(tmp_path), "tracker": "gitlab", "issue_number": 7, "model_id": "local",
        })
        assert new.status_code == 200, new.text
        assert "GitLab issue #7" in app.state.work.tainted_by(new.json()["id"])
        assert run.await_count == 1
        result = mac.post(path + "/7/link-pr", json=project | {"pr_url": url})
        assert result.json()["linked"]
        assert run.await_args.args[0] == ["glab", "issue", "note", "7", "--message", url]
        binding = {"host_kind": "github", "tracker_kind": "gitlab", "tracker_project": "team/sub/project"}
        assert mac.patch("/api/project", params={"path": str(tmp_path)}, json=binding).status_code == 200
        assert mac.get(path, params={"path": str(tmp_path)}).status_code == 200
        assert run.await_args.args[0][3:5] == ["--repo", "https://gitlab.com/team/sub/project"]
        assert not ADAPTERS["gitlab"]._repo
