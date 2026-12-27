"""A fresh copy must leave the original checkout alone."""

from pathlib import Path

from fastapi.testclient import TestClient
from office import client, git, make_repo, own_surroundings  # noqa: F401
from test_sure import CURRENT, see, yes


def test_new_and_existing_copy(client: TestClient, tmp_path: Path) -> None:
    original = make_repo(tmp_path / "original")
    server = tmp_path / "server"
    git(original, "clone", "-q", str(original), str(server))
    git(original, "remote", "add", "origin", str(server))
    start = git(original, "rev-parse", "HEAD")

    def advance(text: str) -> str:
        (server / "new").write_text(text)
        git(server, "add", ".")
        git(server, "commit", "-qm", text)
        return git(server, "rev-parse", "HEAD")

    first = advance("first")
    made = client.post("/api/sessions", json={"workspace_path": str(original), "own_copy": True})
    assert made.is_success, made.text
    copy = Path(made.json()["workspace_path"])
    assert git(copy, "rev-parse", "HEAD") == first
    assert git(original, "rev-parse", "HEAD") == start
    route = "/api/sessions/" + made.json()["id"] + "/git/incoming"
    advance("second")
    pending = client.get(route).json()
    assert pending["count"] == 1
    assert client.post(route, headers=CURRENT, json=pending).status_code == 409
    question = see(client, "POST", route, pending)
    last = advance("third")
    assert client.post(route, headers=yes(question), json=pending).status_code == 409
    assert git(copy, "rev-parse", "HEAD") == first
    pending = client.get(route).json()
    assert pending["count"] == 2
    answer = client.post(route, headers=yes(see(client, "POST", route, pending)), json=pending)
    assert answer.is_success, answer.text
    assert git(copy, "rev-parse", "HEAD") == last
    assert git(original, "rev-parse", "HEAD") == start and not (original / "new").exists()


def test_fetch_switch_and_checkout_on_another_branch(client: TestClient, tmp_path: Path) -> None:
    root = make_repo(tmp_path / "local")
    remote = tmp_path / "remote"
    git(root, "clone", "-q", str(root), str(remote))
    git(root, "remote", "add", "origin", str(remote))
    git(root, "switch", "-qc", "my-work")
    git(root, "commit", "--allow-empty", "-qm", "topic")
    git(remote, "commit", "--allow-empty", "-qm", "main")
    tip = git(root, "rev-parse", "HEAD")
    body = {"workspace_path": str(root), "own_copy": True}
    made = client.post("/api/sessions", json=body).json()
    assert git(Path(made["workspace_path"]), "rev-parse", "HEAD") == git(remote, "rev-parse", "HEAD")
    route = "/api/sessions/" + made["id"] + "/git/incoming"
    assert client.get(route).json()["branch"] == "main"
    assert client.patch("/api/project", params={"path": str(root)}, json={"fetch_before_merge": False}).is_success
    git(root, "remote", "set-url", "origin", str(tmp_path / "missing"))
    made = client.post("/api/sessions", json=body).json()
    assert git(Path(made["workspace_path"]), "rev-parse", "HEAD") == tip
    assert git(root, "rev-parse", "HEAD") == tip
    assert git(root, "branch", "--show-current") == "my-work"
