"""The comparisons on the Changes page."""

import sys
from pathlib import Path

from fastapi.testclient import TestClient
from office import client, git, make_repo, own_surroundings, put  # noqa: F401


def test_change_ranges(client: TestClient, tmp_path: Path) -> None:
    root = make_repo(tmp_path / "repo")
    git(root, "checkout", "-qb", "topic")
    session = client.post("/api/sessions", json={"workspace_path": str(root)}).json()
    url = "/api/sessions/" + session["id"]
    put(root, 4, "committed")
    git(root, "commit", "-am", "Fourth line")
    tip = git(root, "rev-parse", "HEAD")
    put(root, 4, "pending")
    (root / "new.txt").write_text("new")
    (root / ".env").write_text("PRIVATE=never-show-this-value")
    index = (root / ".git/index").read_bytes()
    choices = client.get(url + "/changes?scope=list").json()
    assert choices["ranges"] == {"pending": 2, "main": 2}
    assert choices["commits"][0]["count"] == 1
    assert (root / ".git/index").read_bytes() == index
    commit = url + "/changes?scope=" + tip
    file, = client.get(commit).json()["files"]
    assert "+committed" in file["diff"] and "pending" not in file["diff"]
    body = dict(scope=tip, path=file["path"], content_hash=file["content_hash"], fine=True)
    assert client.put(url + "/fine", json=body).is_success
    assert client.get(commit).json()["files"][0]["is_fine"]
    main = client.get(url + "/changes?scope=main")
    assert "+pending" in main.text and "never-show" not in main.text
    assert not main.json()["files"][0]["is_fine"]
    assert client.put(url + "/fine", json={**body, "scope": "main"}).status_code == 409
    assert client.get(url + "/changes?scope=turn").status_code == 409
    assert client.get(url + "/changes?scope=bad").status_code == 409

def test_multi_ranges(client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "project"
    names = ["one", "two"]
    for name in names:
        make_repo(root / name)
    choices = [{"rel_path": name, "target": "main"} for name in names]
    assert client.patch("/api/project", params={"path": str(root)}, json={"repos": choices}).is_success
    session = client.post("/api/sessions", json={"workspace_path": str(root), "own_copy": True}).json()
    url = "/api/sessions/" + session["id"]
    for name in names:
        put(Path(session["workspace_path"]) / name, 4, name)
    choices = client.get(url + "/changes?scope=list").json()
    assert choices["ranges"]["main"] == 2
    assert len(choices["commits"]) == 2
    files = client.get(url + "/changes?scope=main").json()["files"]
    assert {f["path"] for f in files} == {"one/a.txt", "two/a.txt"}
    file = files[0]
    body = dict(scope="main", path=file["path"], content_hash=file["content_hash"], fine=True)
    assert client.put(url + "/fine", json=body).is_success
    comment = dict(path=file["path"], line=4, side="new", excerpt="one", body="Look here")
    assert client.post(url + "/comments", json=comment).is_success
    found = client.get(url + "/changes?scope=main").json()
    assert found["comments"][0]["body"] == "Look here"
    assert [f["is_fine"] for f in found["files"]] == [True, False]


def test_range_batches_and_counts(client: TestClient, tmp_path: Path) -> None:
    root = make_repo(tmp_path / "history")
    session = client.post("/api/sessions", json={"workspace_path": str(root)}).json()
    url = "/api/sessions/" + session["id"] + "/changes"
    names = [f"file {i}.txt" for i in range(40)] + ["zwei Zeilen – é.txt" if sys.platform == "win32" else "two\nlines.txt"]
    for name in names:
        (root / name).write_text("content " + name)
    git(root, "add", ".")
    git(root, "commit", "-qm", "Names")
    choices = client.get(url, params={"scope": "list"}).json()
    assert [c["count"] for c in choices["commits"]] == [41, 3]
    files = client.get(url, params={"scope": choices["commits"][0]["id"]}).json()["files"]
    assert {file["path"] for file in files} == set(names)
    for file in files:
        assert "+content " + file["path"].splitlines()[0] in file["diff"]
