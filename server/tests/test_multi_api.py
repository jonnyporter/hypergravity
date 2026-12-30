"""Exercise repository selection through the public helper routes."""

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from office import client, git, make_repo, own_surroundings, put  # noqa: F401


@pytest.mark.parametrize("locked", [None, "app", "api"])
def test_choose_commit_land_and_undo(client: TestClient, tmp_path: Path, locked: str | None) -> None:
    root = tmp_path / "project"
    names = ["api", "app"]
    before = {name: git(make_repo(root / name), "rev-parse", "HEAD") for name in names}
    path = {"path": str(root)}
    picture = client.get("/api/project", params=path)
    assert picture.status_code == 200, picture.text
    assert {r["rel_path"] for r in picture.json()["discovered_repos"]} == set(names)
    choices = [{"rel_path": name, "target": "main"} for name in names]
    saved = client.patch("/api/project", params=path, json={"repos": choices})
    assert saved.status_code == 200, saved.text
    ids = {r["rel_path"]: r["id"] for r in saved.json()["repos"]}
    assert ids.keys() == before.keys()
    create = {"workspace_path": str(root), "own_copy": True}
    assert client.post("/api/sessions", json={**create, "repos": ["unknown"]}).status_code == 409
    made = client.post("/api/sessions", json=create)
    assert made.status_code == 200, made.text
    session = made.json()
    url = "/api/sessions/" + session["id"]
    for name in names:
        put(Path(session["workspace_path"]) / name, 4, name)
    edits = client.get(url + "/changes")
    assert edits.status_code == 200, edits.text
    assert sorted(f["path"] for f in edits.json()["files"]) == ["api/a.txt", "app/a.txt"]
    assert len(client.get(url + "/checks").json()["repos"]) == 2
    commit = client.post(url + "/git/commit", json={"repo_commits": [
        {"repo_id": ids[name], "message": "Edit " + name} for name in names
    ]})
    assert commit.status_code == 200 and set(commit.json()["commits"]) == set(ids.values()), commit.text
    work = client.get(url).json()["session"]["work"]
    tips = {r["id"]: {k: r[k] for k in ("tip", "tree", "target_tip")} for r in work["repos"]}
    assert client.post(url + "/land", json={}).status_code == 409
    stale = {k: {**v, "tree": "0" * 40} for k, v in tips.items()}
    assert client.post(url + "/land", json={"expected_tips": stale}).status_code == 409
    assert all(git(root / name, "rev-parse", "HEAD") == before[name] for name in names)
    proposed = {"method": "POST", "path": url + "/land", "body": {"expected_tips": tips}}
    response = client.post("/api/sure", json=proposed)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["reversible"] and preview["tasks"][0]["multi"]
    headers = {"X-Hypergravity-Sure": "1", "X-Hypergravity-Code": preview["code"]}
    accepted = client.post(url + "/land", json={"expected_tips": tips}, headers=headers)
    assert accepted.status_code == 200, accepted.text
    end = time.monotonic() + 150
    while (work := client.get(url).json()["session"]["work"])["landing"] and time.monotonic() < end:
        time.sleep(0.1)
    assert work["main"]["state"] == "in_main", work
    merged = {ids[name]: git(root / name, "rev-parse", "HEAD") for name in names}
    assert all(merged[ids[name]] != before[name] for name in names)

    def undo(tips: dict[str, str], *, only_safe: bool = False) -> Response:
        body = {"landing_id": work["landing_id"], "expected_tips": tips}
        if only_safe:
            body["only_safe"] = True
        proposed = {"method": "POST", "path": url + "/undo-merge", "body": body}
        approved = client.post("/api/sure", json=proposed).json()
        headers = {"X-Hypergravity-Sure": "1", "X-Hypergravity-Code": approved["code"]}
        return client.post(url + "/undo-merge", json=body, headers=headers)

    remaining = merged
    if locked:
        # Undo visits app before api. Either ref can be locked when Git tries to write it.
        lock = root / locked / ".git/refs/heads/main.lock"
        lock.touch(exist_ok=False)
        try:
            stopped = undo(merged)
        finally:
            lock.unlink()
        remaining = merged if locked == "app" else {ids["api"]: merged[ids["api"]]}
        for name in names:
            assert git(root / name, "rev-parse", "HEAD") == remaining.get(ids[name], before[name])
            assert git(root / name, "status", "--porcelain") == ""
        state = stopped.json()
        assert stopped.status_code == 409 and locked in state["detail"]
        assert set(state["skipped"]) == set(remaining)
        assert set(state["reverted"]) == set(merged) - set(remaining)
        assert state["work"]["landing_id"] == work["landing_id"]
        rows = state["work"]["repos"]
        assert {r["id"]: r["target_tip"] for r in rows if r["landing_state"] == "merged"} == remaining

    result = undo(remaining, only_safe=remaining != merged)
    assert result.status_code == 200, result.text
    assert result.json()["phase"] == "rolled_back" and not result.json()["skipped"]
    assert all(git(root / name, "status", "--porcelain") == "" for name in names)
    assert all(git(root / name, "rev-parse", "HEAD") == before[name] for name in names)


def test_default_selection_checks_and_stale_push(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "project"
    names = ("api", "app", "docs")
    for name in names:
        make_repo(root / name)
    path = {"path": str(root)}
    choices = [{"rel_path": name, "target": "main", "read_only": name == "docs"} for name in names]
    saved = client.patch("/api/project", params=path, json={"repos": choices})
    assert saved.status_code == 200, saved.text
    ids = {r["rel_path"]: r["id"] for r in saved.json()["repos"]}
    made = client.post("/api/sessions", json={"workspace_path": str(root)})
    assert made.status_code == 200, made.text
    session = made.json()
    url = "/api/sessions/" + session["id"]
    folder = Path(session["workspace_path"])
    assert folder != root and not (folder / "docs").exists()
    put(folder / "api", 4, "api")
    edits = client.get(url + "/changes").json()
    assert next(r for r in edits["repos"] if r["id"] == ids["docs"])["read_only"]
    check = {"trust": [{"command": "grep -q api a.txt"}]}
    assert client.post(url + "/checks", json={**check, "repo": ids["docs"]}).status_code == 409
    run = client.post(url + "/checks", json={**check, "repo": ids["api"]})
    assert run.status_code == 200, run.text
    end = time.monotonic() + 150
    while True:
        groups = {r["id"]: r for r in client.get(url + "/checks").json()["repos"]}
        result = groups[ids["api"]]["checks"][0]["result"]
        if result and result["state"] == "passed":
            break
        assert time.monotonic() < end, result
        time.sleep(0.15)
    assert not groups[ids["app"]]["has_changes"]
    assert client.post(url + "/git/push").status_code == 409
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", str(remote))
    git(folder / "api", "remote", "add", "origin", str(remote))
    item = {"repo_id": ids["api"], "expected_tip": "stale"}
    assert client.post(url + "/push-all", json={"repos": [item]}).status_code == 409
    assert client.post(url + "/pull-requests", json={"items": [{**item, "title": "Change"}]}).status_code == 409
    assert not git(remote, "branch")
    assert client.get(url + "/clash", params={"repo": "unknown"}).status_code == 409
    secret = "editorial_friday_privacy_1726"
    (root / "docs" / ".env").write_text(f"KEY={secret}\n")
    private = client.post(url + "/git/commit", json={"repo_commits": [{"repo_id": ids["api"], "message": secret}]})
    assert private.status_code == 409 and secret not in private.text
    assert git(folder / "api", "status", "--porcelain")


def test_project_headline_counts_selected_repositories(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "suite"
    for name in ("api", "app", "docs"):
        make_repo(root / name)
    path = {"path": str(root)}
    choices = [{"rel_path": name, "target": "main"} for name in ("api", "app")]
    saved = client.patch("/api/project", params=path, json={"repos": choices})
    assert saved.status_code == 200, saved.text
    assert saved.json()["headline"] == "2 repositories selected"
    assert client.get("/api/project", params=path).json()["headline"] == "2 repositories selected"
