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


def made_from(client: TestClient, root: Path) -> tuple[str, str]:
    """The commit a new copy of the project starts from, and the branch it goes back into."""
    made = client.post("/api/sessions", json={"workspace_path": str(root), "own_copy": True})
    assert made.is_success, made.text
    record = client.app.state.work.record_of(made.json()["id"])  # type: ignore[attr-defined]
    return git(Path(made.json()["workspace_path"]), "rev-parse", "HEAD"), record.target


def test_a_copy_starts_from_the_open_branch(client: TestClient, tmp_path: Path) -> None:
    root = make_repo(tmp_path / "local")
    remote = tmp_path / "remote"
    git(root, "clone", "-q", str(root), str(remote))
    git(root, "remote", "add", "origin", str(remote))
    git(remote, "commit", "--allow-empty", "-qm", "main")
    newest = git(remote, "rev-parse", "HEAD")
    assert made_from(client, root) == (newest, "main")

    # Somebody in the middle of something else wants help with that, not with main.
    git(root, "switch", "-qc", "my-work")
    git(root, "commit", "--allow-empty", "-qm", "topic")
    tip = git(root, "rev-parse", "HEAD")
    assert made_from(client, root) == (tip, "my-work")
    assert git(root, "rev-parse", "HEAD") == tip and git(root, "branch", "--show-current") == "my-work"

    # Once it is on the server too, what others added there comes along.
    git(root, "push", "-q", "origin", "my-work")
    git(remote, "switch", "-q", "my-work")
    git(remote, "commit", "--allow-empty", "-qm", "from somebody else")
    assert made_from(client, root) == (git(remote, "rev-parse", "HEAD"), "my-work")

    assert client.patch("/api/project", params={"path": str(root)}, json={"fetch_before_merge": False}).is_success
    git(remote, "commit", "--allow-empty", "-qm", "even newer")
    assert made_from(client, root) != (git(remote, "rev-parse", "HEAD"), "my-work")


def test_work_that_is_only_here_is_never_left_out(client: TestClient, tmp_path: Path) -> None:
    root = make_repo(tmp_path / "local")
    remote = tmp_path / "remote"
    git(root, "clone", "-q", str(root), str(remote))
    git(root, "remote", "add", "origin", str(remote))
    git(root, "commit", "--allow-empty", "-qm", "not pushed yet")
    git(remote, "commit", "--allow-empty", "-qm", "from somebody else")
    assert made_from(client, root) == (git(root, "rev-parse", "HEAD"), "main")


def test_a_server_that_does_not_answer_never_stops_a_session(client: TestClient, tmp_path: Path) -> None:
    root = make_repo(tmp_path / "local")
    tip = git(root, "rev-parse", "HEAD")
    # A project whose server is new and empty.
    git(tmp_path, "init", "-q", "--bare", str(tmp_path / "empty.git"))
    git(root, "remote", "add", "origin", str(tmp_path / "empty.git"))
    assert made_from(client, root) == (tip, "main")
    # No network: what was fetched before is still the newest that is known.
    remote = tmp_path / "remote"
    git(root, "clone", "-q", str(root), str(remote))
    git(remote, "commit", "--allow-empty", "-qm", "newer")
    git(root, "remote", "set-url", "origin", str(remote))
    git(root, "fetch", "-q", "origin")
    git(root, "remote", "set-url", "origin", str(tmp_path / "missing"))
    assert made_from(client, root) == (git(remote, "rev-parse", "HEAD"), "main")
    assert git(root, "rev-parse", "HEAD") == tip
