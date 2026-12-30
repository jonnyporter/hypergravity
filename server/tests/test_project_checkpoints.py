"""Git init, manual checkpoints, secret isolation, race guards, phone auth, and web pages."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient
from office import git, make_repo, needs_engine, own_surroundings  # noqa: F401

from hypergravity_server import git_merge, git_work, words
from hypergravity_server.config import ServerConfig, decode_key, load_or_create_config
from hypergravity_server.db import Database
from hypergravity_server.engine import EngineProblem
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.main import create_app
from hypergravity_server.work import Facts
from tests.phone import DoorPhone, Keys
from tests.test_channel import free_socket

_AUTH = {"Authorization": "Bearer key-of-some-length"}


@contextmanager
def _mac_client(tmp_path: Path, *, default_workspace: Path | None = None) -> Iterator[TestClient]:
    app = create_app(
        config=ServerConfig(
            token="key-of-some-length",
            default_workspace=str(default_workspace or tmp_path),
        ),
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        client.headers.update(_AUTH)
        yield client


def _assert_no_secret(store: Path, repo: Path, markers: list[str]) -> None:
    assert store.exists()
    for item in store.rglob("*"):
        if not item.is_file():
            continue
        data = item.read_bytes()
        for marker in markers:
            assert marker.encode() not in data, f"Found secret marker in {item}"

    raw_refs = git(repo, "for-each-ref", "--format=%(refname)", "refs/deckel/checkpoints", "refs/oovra/cp")
    refs = [line for line in raw_refs.splitlines() if line]
    assert any(ref.startswith("refs/deckel/checkpoints/") for ref in refs)
    assert any(ref.startswith("refs/oovra/cp/") for ref in refs)

    objects = [
        line.split(" ", 1)[0]
        for line in git(repo, "rev-list", "--objects", *refs).splitlines()
        if line
    ]
    assert objects
    batch = subprocess.run(
        ["git", "cat-file", "--batch"],
        cwd=repo,
        input=("\n".join(objects) + "\n").encode(),
        capture_output=True,
        check=True,
    ).stdout
    for marker in markers:
        assert marker.encode() not in batch, "Found secret marker in checkpoint ref objects"


def test_non_session_web_pages(tmp_path: Path) -> None:
    plain = tmp_path / "static-site"
    plain.mkdir()
    (plain / "index.html").write_text("<h1>Index</h1>")
    (plain / "about.html").write_text("<h1>About</h1>")
    (plain / "Docs.html").write_text("<h1>Docs</h1>")
    (plain / ".hidden.html").write_text("<h1>Hidden</h1>")
    (plain / "readme.md").write_text("hello")
    (plain / "sub").mkdir()
    (plain / "sub" / "nested.html").write_text("<h1>Nested</h1>")
    (plain / "symlink.html").symlink_to(plain / "about.html")

    with _mac_client(tmp_path) as client:
        answer = client.get("/api/project", params={"path": str(plain)})
        assert answer.status_code == 200
        body = answer.json()
        assert body["has_git"] is False
        assert body["headline"] == words.NO_GIT_HERE
        assert body["web_pages"] == ["index.html", "about.html", "Docs.html"]


@needs_engine
def test_init_guards_default_branch_and_refresh_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "users" / "me"
    fake_home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))

    plain = fake_home / "site"
    sub = plain / "sub"
    sub.mkdir(parents=True)
    (plain / "index.html").write_text("<h1>Site</h1>")
    nested = make_repo(plain / "api")

    custom = fake_home / "custom"
    custom.mkdir()

    # Clear init.defaultBranch so the helper chooses main.
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("[user]\nname = Test\nemail = test@localhost\n")

    with _mac_client(tmp_path) as client:
        for forbidden in (fake_home, fake_home.parent, Path(tmp_path.anchor)):
            reply = client.post("/api/project/init", params={"path": str(forbidden)}, json={})
            assert reply.status_code == 403
            assert reply.json()["detail"] == words.CANNOT_INIT_HERE

        session = client.post("/api/sessions", json={"workspace_path": str(sub)}).json()
        nested_idle = client.post("/api/sessions", json={"workspace_path": str(nested)}).json()
        nested_copy = client.post("/api/sessions", json={"workspace_path": str(nested), "own_copy": True}).json()
        vanishing = client.post("/api/sessions", json={"workspace_path": str(sub)}).json()
        work = client.app.state.work  # type: ignore[attr-defined]
        sub_rec = work.record_of(session["id"])
        sub_rec.root = str(sub.resolve())
        sub_rec.touched = ["note.txt"]
        sub_rec.facts = Facts(is_repo=False, files=1)
        (sub / "note.txt").write_text("sub note\n")
        (plain / "note.txt").write_text("root decoy\n")

        nested_seen = object()
        work.projects._seen[str(plain.resolve())] = object()  # type: ignore[assignment]
        work.projects._seen[str(sub.resolve())] = object()  # type: ignore[assignment]
        work.projects._seen[str(nested.resolve())] = nested_seen  # type: ignore[assignment]

        looked: list[str] = []
        watched: list[bool] = []
        real_look_soon = work.look_soon
        real_watch = work._watch
        real_save = work.save

        async def save_and_forget(sid: str) -> None:
            await real_save(sid)
            if sid == vanishing["id"]:
                work.forget(sid)

        monkeypatch.setattr(work, "look_soon", lambda sid: (looked.append(sid), real_look_soon(sid)))
        monkeypatch.setattr(work, "_watch", lambda: (watched.append(True), real_watch()))
        monkeypatch.setattr(work, "save", save_and_forget)

        reply = client.post("/api/project/init", params={"path": str(plain)}, json={})
        assert reply.status_code == 200
        body = reply.json()
        assert body["has_git"] is True
        assert body["headline"] == words.NOTHING_COMMITTED_HERE
        assert body["web_pages"] == ["index.html"]
        assert git(plain, "symbolic-ref", "--short", "HEAD") == "main"
        assert git(plain, "rev-list", "--count", "--all") == "0"
        assert str(sub.resolve()) not in work.projects._seen
        assert work.projects._seen[str(nested.resolve())] is nested_seen
        assert sub_rec.project == str(plain.resolve())
        assert sub_rec.root == str(plain.resolve())
        assert sub_rec.touched == ["sub/note.txt"]
        assert work.own_files(session["id"]) == ["sub/note.txt"]
        assert work.record_of(nested_idle["id"]).project == str(nested.resolve())
        assert work.record_of(nested_copy["id"]).project == str(nested.resolve())
        assert vanishing["id"] not in work._lives
        assert session["id"] in looked
        assert nested_idle["id"] not in looked
        assert nested_copy["id"] not in looked
        assert watched

        assert client.portal is not None
        client.portal.call(lambda: git_work.commit(str(sub), "Add sub note", only=work.own_files(session["id"])))
        assert git(plain, "show", "--name-only", "--format=", "HEAD") == "sub/note.txt"

        again = client.post("/api/project/init", params={"path": str(plain)}, json={})
        assert again.status_code == 409
        assert again.json()["detail"] == words.ALREADY_HAS_GIT

        gitconfig.write_text("[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = trunk\n")
        custom_reply = client.post("/api/project/init", params={"path": str(custom)}, json={})
        assert custom_reply.status_code == 200
        assert git(custom, "symbolic-ref", "--short", "HEAD") == "trunk"


@needs_engine
def test_checkpoints_lifecycle_validation_and_scoped_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    other = make_repo(tmp_path / "other")

    with _mac_client(tmp_path) as client:
        here = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
        elsewhere = client.post("/api/sessions", json={"workspace_path": str(other)}).json()
        work = client.app.state.work  # type: ignore[attr-defined]

        assert client.get("/api/project/checkpoints", params={"path": str(repo)}).json() == {"checkpoints": []}

        (repo / "a.txt").write_text("checkpoint a\n")
        (repo / "b.txt").write_text("checkpoint b\n")
        saved = client.post(
            "/api/project/checkpoints", params={"path": str(repo)}, json={"label": "Before refactor"}
        )
        assert saved.status_code == 200
        cp = saved.json()
        assert cp["title"] == "Before refactor"
        assert cp["kind"] == "by_hand"
        assert cp["branch"] == "main"
        assert cp["files"] == 2

        listed = client.get("/api/project/checkpoints", params={"path": str(repo)}).json()["checkpoints"]
        assert [item["id"] for item in listed] == [cp["id"]]

        # Input validation and missing checkpoint id.
        assert client.post("/api/project/checkpoints", params={"path": str(repo)}, json={"label": "x" * 121}).status_code == 422
        assert client.post(f"/api/project/checkpoints/{cp['id']}/preview", params={"path": str(repo)}, json={"files": []}).status_code == 422
        assert client.post(f"/api/project/checkpoints/{cp['id']}/restore", params={"path": str(repo)}, json={"files": []}).status_code == 422
        assert client.post(f"/api/project/checkpoints/{cp['id']}/preview", params={"path": str(repo)}, json={"files": ["../outside"]}).status_code == 422
        assert client.post(f"/api/project/checkpoints/{cp['id']}/preview", params={"path": str(repo)}, json={"files": ["/etc/passwd"]}).status_code == 422
        for dot_path in (".", "./", "./."):
            assert client.post(f"/api/project/checkpoints/{cp['id']}/preview", params={"path": str(repo)}, json={"files": [dot_path]}).status_code == 422
            assert client.post(f"/api/project/checkpoints/{cp['id']}/restore", params={"path": str(repo)}, json={"files": [dot_path]}).status_code == 422
        too_many = [f"f{index}.txt" for index in range(2001)]
        assert client.post(f"/api/project/checkpoints/{cp['id']}/restore", params={"path": str(repo)}, json={"files": too_many}).status_code == 422

        missing_preview = client.post("/api/project/checkpoints/does-not-exist/preview", params={"path": str(repo)}, json={"files": None})
        assert missing_preview.status_code == 404
        assert missing_preview.json()["detail"] == words.NO_SUCH_CHECKPOINT
        missing_restore = client.post("/api/project/checkpoints/does-not-exist/restore", params={"path": str(repo)}, json={"files": None})
        assert missing_restore.status_code == 404
        assert missing_restore.json()["detail"] == words.NO_SUCH_CHECKPOINT

        (repo / "a.txt").write_text("edited a\n")
        (repo / "b.txt").write_text("edited b\n")
        (repo / "drift.txt").write_text("new file\n")

        full_preview = client.post(f"/api/project/checkpoints/{cp['id']}/preview", params={"path": str(repo)}, json={"files": None})
        assert full_preview.status_code == 200
        preview_body = full_preview.json()
        assert preview_body["branch_moved"] is False
        assert {entry["path"] for entry in preview_body["changes"]} == {"a.txt", "b.txt", "drift.txt"}

        one_preview = client.post(f"/api/project/checkpoints/{cp['id']}/preview", params={"path": str(repo)}, json={"files": ["a.txt"]})
        assert [entry["path"] for entry in one_preview.json()["changes"]] == ["a.txt"]

        looked: list[str] = []
        real_look_soon = work.look_soon
        monkeypatch.setattr(work, "look_soon", lambda sid: (looked.append(sid), real_look_soon(sid)))

        single = client.post(f"/api/project/checkpoints/{cp['id']}/restore", params={"path": str(repo)}, json={"files": ["a.txt"]})
        assert single.status_code == 200
        assert single.json()["files"] == ["a.txt"]
        assert (repo / "a.txt").read_text() == "checkpoint a\n"
        assert (repo / "b.txt").read_text() == "edited b\n"
        assert (repo / "drift.txt").exists()
        assert here["id"] in looked
        assert elsewhere["id"] not in looked

        restored = client.post(f"/api/project/checkpoints/{cp['id']}/restore", params={"path": str(repo)}, json={"files": None})
        assert restored.status_code == 200
        restored_body = restored.json()
        assert restored_body["moved_aside"] == ["drift.txt"]
        assert restored_body["moved_to"] and Path(restored_body["moved_to"], "drift.txt").exists()
        assert restored_body["before"]["kind"] == "before"
        assert (repo / "b.txt").read_text() == "checkpoint b\n"
        assert not (repo / "drift.txt").exists()

        # Newer edits outside the undo path list must stay untouched.
        (repo / "unrelated.txt").write_text("keep me\n")
        undo_files = restored_body["files"] + restored_body["moved_aside"]
        undone = client.post(
            f"/api/project/checkpoints/{restored_body['before']['id']}/restore",
            params={"path": str(repo)},
            json={"files": undo_files, "is_undo": True},
        )
        assert undone.status_code == 200
        assert (repo / "b.txt").read_text() == "edited b\n"
        assert (repo / "drift.txt").read_text() == "new file\n"
        assert (repo / "unrelated.txt").read_text() == "keep me\n"


@needs_engine
def test_checkpoints_secret_isolation_end_to_end(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / ".env.example").write_text("API_KEY=example-v1\n")
    git(repo, "add", ".env.example")
    git(repo, "commit", "-qm", "Add env example")

    first_secrets = {
        ".env": "SECRET_MARKER_DOT_ENV_ONE_73829",
        ".env.local": "SECRET_MARKER_ENV_LOCAL_ONE_49102",
        "prod.env": "SECRET_MARKER_PROD_ENV_ONE_61048",
    }
    second_secrets = {
        ".env": "SECRET_MARKER_DOT_ENV_TWO_88310",
        ".env.local": "SECRET_MARKER_ENV_LOCAL_TWO_55219",
        "prod.env": "SECRET_MARKER_PROD_ENV_TWO_99041",
    }
    all_markers = [*first_secrets.values(), *second_secrets.values()]

    with _mac_client(tmp_path) as client:
        for name, marker in first_secrets.items():
            (repo / name).write_text(f"TOKEN={marker}\n")
        (repo / "a.txt").write_text("saved a\n")
        (repo / ".env.example").write_text("API_KEY=example-v2\n")

        saved = client.post("/api/project/checkpoints", params={"path": str(repo)}, json={"label": "With secrets"})
        assert saved.status_code == 200
        cp_id = saved.json()["id"]
        assert saved.json()["files"] == 2

        for name, marker in second_secrets.items():
            (repo / name).write_text(f"TOKEN={marker}\n")
        (repo / "a.txt").write_text("later a\n")
        (repo / ".env.example").write_text("API_KEY=example-v3\n")

        preview = client.post(f"/api/project/checkpoints/{cp_id}/preview", params={"path": str(repo)}, json={"files": None})
        assert preview.status_code == 200
        assert {entry["path"] for entry in preview.json()["changes"]} == {"a.txt", ".env.example"}

        secret_only = client.post(
            f"/api/project/checkpoints/{cp_id}/preview",
            params={"path": str(repo)},
            json={"files": [".env", "prod.env"]},
        )
        assert secret_only.status_code == 200
        assert secret_only.json()["changes"] == []

        restored = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
        assert restored.status_code == 200
        assert set(restored.json()["files"]) == {"a.txt", ".env.example"}
        assert (repo / "a.txt").read_text() == "saved a\n"
        assert (repo / ".env.example").read_text() == "API_KEY=example-v2\n"
        for name, marker in second_secrets.items():
            assert (repo / name).read_text() == f"TOKEN={marker}\n"

        store = tmp_path / "home" / "engine"
        _assert_no_secret(store, repo, all_markers)


@needs_engine
def test_restore_409_guards_and_lander_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    sub = repo / "sub"
    sub.mkdir()
    sub_link = tmp_path / "sub-link"
    sub_link.symlink_to(sub)
    other = make_repo(tmp_path / "other")

    with _mac_client(tmp_path) as client:
        root_session = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
        sub_session = client.post("/api/sessions", json={"workspace_path": str(sub_link)}).json()
        cp_id = client.post("/api/project/checkpoints", params={"path": str(repo)}, json={"label": "Base"}).json()["id"]
        (repo / "a.txt").write_text("changed\n")

        agent = client.app.state.agent  # type: ignore[attr-defined]
        lander = client.app.state.work.lander  # type: ignore[attr-defined]

        # Direct WorkLander.is_busy checks.
        assert not lander.is_busy(str(repo))
        repo_link = tmp_path / "repo-link"
        repo_link.symlink_to(repo)
        lander._lines[str(repo_link)] = [object()]
        assert lander.is_busy(str(repo))
        assert not lander.is_busy(str(other))
        lander._lines.clear()

        lock = lander._turns.setdefault(str(repo_link), asyncio.Lock())
        assert client.portal is not None
        client.portal.call(lock.acquire)
        try:
            assert lander.is_busy(str(repo))
        finally:
            lock.release()
        assert not lander.is_busy(str(repo))

        # Running session at project root.
        monkeypatch.setattr(agent, "is_running", lambda sid: sid == root_session["id"])
        busy_root = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
        assert busy_root.status_code == 409
        assert busy_root.json()["detail"] == words.PROJECT_BUSY
        assert (repo / "a.txt").read_text() == "changed\n"

        # Running session inside canonical subdirectory (passed through a symlink).
        monkeypatch.setattr(agent, "is_running", lambda sid: sid == sub_session["id"])
        busy_sub = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
        assert busy_sub.status_code == 409
        assert busy_sub.json()["detail"] == words.PROJECT_BUSY
        assert (repo / "a.txt").read_text() == "changed\n"
        monkeypatch.setattr(agent, "is_running", lambda sid: False)

        # Busy WorkLander.
        lander._lines[str(repo)] = [object()]
        try:
            busy_lander = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
            assert busy_lander.status_code == 409
            assert busy_lander.json()["detail"] == words.MERGE_IN_PROGRESS
            assert (repo / "a.txt").read_text() == "changed\n"
        finally:
            lander._lines.clear()

        # Merge in progress in Git.
        git(repo, "switch", "-qc", "side")
        (repo / "c.txt").write_text("side\n")
        git(repo, "add", "c.txt")
        git(repo, "commit", "-qm", "Side")
        git(repo, "switch", "-q", "main")
        git(repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        try:
            merging = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
            assert merging.status_code == 409
            assert merging.json()["detail"] == words.MERGE_IN_PROGRESS
            assert (repo / "a.txt").read_text() == "changed\n"
        finally:
            git(repo, "merge", "--abort")

        # Race guard: a landing starts while git_merge.is_merging is awaiting.
        async def starts_landing_mid_check(root: str) -> bool:
            lander._lines[root] = [object()]
            return False

        monkeypatch.setattr(git_merge, "is_merging", starts_landing_mid_check)
        try:
            raced = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
            assert raced.status_code == 409
            assert raced.json()["detail"] == words.MERGE_IN_PROGRESS
            assert (repo / "a.txt").read_text() == "changed\n"
        finally:
            lander._lines.clear()

        # Race guard: a new session is created in repo and starts running while git_merge.is_merging awaits.
        created_ids: list[str] = []

        async def creates_running_session_mid_check(root: str) -> bool:
            created = await client.app.state.db.create_session(  # type: ignore[attr-defined]
                title="Mid-check", workspace_path=str(repo), agent_id="claude", agent_mode="agent", model_id="default"
            )
            created_ids.append(created.id)
            return False

        monkeypatch.setattr(git_merge, "is_merging", creates_running_session_mid_check)
        monkeypatch.setattr(agent, "is_running", lambda sid: sid in created_ids)
        raced_new = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
        assert raced_new.status_code == 409
        assert raced_new.json()["detail"] == words.PROJECT_BUSY
        assert (repo / "a.txt").read_text() == "changed\n"

        # Race guard: an idle session in another repo moves into repo and starts running mid-check.
        moved = client.post("/api/sessions", json={"workspace_path": str(other)}).json()

        async def moves_running_session_mid_check(root: str) -> bool:
            await client.app.state.db.update_session(moved["id"], workspace_path=str(repo))  # type: ignore[attr-defined]
            return False

        monkeypatch.setattr(git_merge, "is_merging", moves_running_session_mid_check)
        monkeypatch.setattr(agent, "is_running", lambda sid: sid == moved["id"])
        raced_move = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
        assert raced_move.status_code == 409
        assert raced_move.json()["detail"] == words.PROJECT_BUSY
        assert (repo / "a.txt").read_text() == "changed\n"


@needs_engine
def test_restore_409_on_other_git_operations(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    with _mac_client(tmp_path) as client:
        cp_id = client.post("/api/project/checkpoints", params={"path": str(repo)}, json={"label": "Clean"}).json()["id"]

        # Create conflicting branches on line 1 of a.txt.
        git(repo, "switch", "-qc", "side")
        (repo / "a.txt").write_text("side line\n")
        git(repo, "commit", "-qam", "Side edit")
        side_commit = git(repo, "rev-parse", "HEAD")
        git(repo, "switch", "-q", "main")
        (repo / "a.txt").write_text("main line\n")
        git(repo, "commit", "-qam", "Main edit")
        main_commit = git(repo, "rev-parse", "HEAD")

        # Conflicted cherry-pick.
        cp_res = subprocess.run(["git", "cherry-pick", side_commit], cwd=repo, capture_output=True)
        assert cp_res.returncode != 0
        try:
            reply = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
            assert reply.status_code == 409
            assert reply.json()["detail"] == words.MERGE_IN_PROGRESS
            assert "<<<<<<" in (repo / "a.txt").read_text()
        finally:
            git(repo, "cherry-pick", "--abort")

        # Conflicted revert.
        (repo / "a.txt").write_text("later line\n")
        git(repo, "commit", "-qam", "Later edit")
        rev_res = subprocess.run(["git", "revert", main_commit], cwd=repo, capture_output=True)
        assert rev_res.returncode != 0
        try:
            reply = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
            assert reply.status_code == 409
            assert reply.json()["detail"] == words.MERGE_IN_PROGRESS
            assert "<<<<<<" in (repo / "a.txt").read_text()
        finally:
            git(repo, "revert", "--abort")

        # Conflicted rebase.
        git(repo, "switch", "-q", "side")
        reb_res = subprocess.run(["git", "rebase", "main"], cwd=repo, capture_output=True)
        assert reb_res.returncode != 0
        try:
            reply = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
            assert reply.status_code == 409
            assert reply.json()["detail"] == words.MERGE_IN_PROGRESS
            assert "<<<<<<" in (repo / "a.txt").read_text()
        finally:
            git(repo, "rebase", "--abort")

        # Conflicted stash pop.
        git(repo, "switch", "-q", "main")
        (repo / "a.txt").write_text("stashed line\n")
        git(repo, "stash", "-q")
        (repo / "a.txt").write_text("newer main line\n")
        git(repo, "commit", "-qam", "Newer main")
        pop_res = subprocess.run(["git", "stash", "pop"], cwd=repo, capture_output=True)
        assert pop_res.returncode != 0
        try:
            reply = client.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None})
            assert reply.status_code == 409
            assert reply.json()["detail"] == words.MERGE_IN_PROGRESS
            assert "<<<<<<" in (repo / "a.txt").read_text()
        finally:
            git(repo, "reset", "-q", "--hard", "HEAD")
            git(repo, "stash", "drop", "-q")


@needs_engine
async def test_restore_blocks_lander_and_agent_and_refreshes_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    config = ServerConfig(token="key-of-some-length", default_workspace=str(tmp_path))
    app = create_app(
        config=config,
        db=Database(tmp_path / "home" / "test.db"),
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_mdns=False,
        enable_wormhole=False,
    )
    async with (
        asyncio.timeout(30),
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
        ) as mac,
    ):
        copy_json = (await mac.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}, headers=_AUTH)).json()
        local_json = (await mac.post("/api/sessions", json={"workspace_path": str(repo)}, headers=_AUTH)).json()
        cp_id = (await mac.post("/api/project/checkpoints", params={"path": str(repo)}, json={"label": "Base"}, headers=_AUTH)).json()["id"]

        work = app.state.work
        checkpoints = work.checkpoints
        lander = work.lander
        copy_session = await app.state.db.get_session(copy_json["id"])
        local_session = await app.state.db.get_session(local_json["id"])
        assert copy_session is not None and local_session is not None

        entered = asyncio.Event()
        release = asyncio.Event()
        looked: list[str] = []
        real_ask = work._engine.ask
        real_look_soon = work.look_soon

        async def slow_failing_go_back(what: str, **given: Any) -> dict[str, Any]:
            if what == "go_back":
                entered.set()
                await release.wait()
                raise EngineProblem(words.TOOK_TOO_LONG)
            return await real_ask(what, **given)

        monkeypatch.setattr(work._engine, "ask", slow_failing_go_back)
        monkeypatch.setattr(work, "look_soon", lambda sid: (looked.append(sid), real_look_soon(sid)))

        restore_task = asyncio.create_task(
            mac.post(f"/api/project/checkpoints/{cp_id}/restore", params={"path": str(repo)}, json={"files": None}, headers=_AUTH)
        )
        await entered.wait()

        assert checkpoints.is_restoring(str(repo))
        assert checkpoints.is_restoring(str(repo / "sub"))
        with pytest.raises(GitProblem, match=words.RESTORE_IN_PROGRESS):
            await lander.start(copy_session, None)
        with pytest.raises(GitProblem, match=words.RESTORE_IN_PROGRESS):
            await lander.made_ready(local_session)
        assert not lander.is_busy(str(repo))

        release.set()
        reply = await restore_task
        assert reply.status_code == 409
        assert reply.json()["detail"] == words.TOOK_TOO_LONG
        assert not checkpoints.is_restoring(str(repo))
        assert local_session.id in looked
        assert copy_session.id in looked


@needs_engine
async def test_phone_guard_allows_copy_path_and_blocks_unknown(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    plain_known = tmp_path / "plain-known"
    plain_known.mkdir()
    nested_repo = make_repo(plain_known / "nested-repo")
    unknown = tmp_path / "unknown"
    unknown.mkdir()
    (unknown / "index.html").write_text("<h1>Private</h1>")
    missing_unknown = tmp_path / "does-not-exist"
    regular_file = tmp_path / "secret.txt"
    regular_file.write_text("nope")
    default_dir = tmp_path / "default-workspace"
    default_dir.mkdir()

    config = load_or_create_config()
    config.default_workspace = str(default_dir)
    listener = free_socket()
    port = listener.getsockname()[1]
    app = create_app(
        config=config,
        db=Database(tmp_path / "home" / "test.db"),
        network=listener,
        lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
        enable_wormhole=False,
        enable_mdns=False,
    )
    bearer = {"Authorization": f"Bearer {config.token}"}

    async with (
        asyncio.timeout(30),
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://mac",
        ) as mac,
    ):
        copy_session = (await mac.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}, headers=bearer)).json()
        await mac.post("/api/sessions", json={"workspace_path": str(plain_known)}, headers=bearer)
        copy_path = copy_session["workspace_path"]

        book = app.state.devices
        phone = await DoorPhone.connect(Keys(decode_key(book.public_key), decode_key(book.invite())), port)
        try:
            assert (await phone.get(f"/api/project?path={quote(str(repo), safe='')}")).status == 200
            from_copy = await phone.get(f"/api/project?path={quote(copy_path, safe='')}")
            assert from_copy.status == 200
            assert from_copy.json()["path"] == str(repo)
            assert (await phone.get(f"/api/project/checkpoints?path={quote(copy_path, safe='')}")).status == 200

            for blocked in (unknown, missing_unknown, regular_file, default_dir, nested_repo):
                reply = await phone.get(f"/api/project?path={quote(str(blocked), safe='')}")
                assert reply.status == 403
                assert reply.json()["detail"] == words.NO_KNOWN_PROJECT

            blocked_init = await phone.request("POST", f"/api/project/init?path={quote(str(unknown), safe='')}", json={})
            assert blocked_init.status == 403
            assert blocked_init.json()["detail"] == words.MAC_ONLY

            allowed_init = await phone.request("POST", f"/api/project/init?path={quote(str(plain_known), safe='')}", json={})
            assert allowed_init.status == 403
            assert allowed_init.json()["detail"] == words.MAC_ONLY
            assert not (plain_known / ".git").exists()
            local = await mac.post("/api/project/init", params={"path": str(plain_known)}, headers=bearer)
            assert local.status_code == 200 and local.json()["has_git"] is True

            mac_unknown = await mac.get("/api/project", params={"path": str(unknown)}, headers=bearer)
            assert mac_unknown.status_code == 200
            assert mac_unknown.json()["web_pages"] == ["index.html"]
            mac_init = await mac.post("/api/project/init", params={"path": str(unknown)}, json={}, headers=bearer)
            assert mac_init.status_code == 200
            assert mac_init.json()["has_git"] is True
        finally:
            await phone.leave()


@pytest.mark.parametrize("timed_out", [False, True])
async def test_restore_stays_busy_until_the_engine_acknowledges_cancel(tmp_path, monkeypatch, timed_out):
    from unittest.mock import AsyncMock, Mock
    from hypergravity_server.engine import Engine
    from hypergravity_server.work_checkpoints import CheckpointConflict, WorkCheckpoints

    engine = Engine(store=tmp_path)
    started, cancelled = asyncio.Event(), asyncio.Event()
    messages = []

    async def send(message):
        messages.append(message)
        (cancelled if message["do"] == "cancel" else started).set()

    monkeypatch.setattr(engine, "_running", AsyncMock(return_value=Mock(send=send)))
    checkpoints = WorkCheckpoints(Mock(), engine, Mock(records={}))
    monkeypatch.setattr(checkpoints, "_ensure_idle", AsyncMock())
    monkeypatch.setattr("hypergravity_server.work_checkpoints.project_of", AsyncMock(return_value=str(tmp_path)))
    if timed_out:
        ask = engine.ask

        async def short_limit(what, **given):
            return await ask(what, **{**given, "limit": 0.05})

        monkeypatch.setattr(engine, "ask", short_limit)
    async with asyncio.timeout(3):
        request = asyncio.create_task(checkpoints.restore(str(tmp_path), "before"))
        await started.wait()
        if not timed_out:
            request.cancel()
        with pytest.raises(EngineProblem if timed_out else asyncio.CancelledError):
            await request
        await cancelled.wait()
        assert checkpoints.is_restoring(str(tmp_path / "nested"))
        with pytest.raises(CheckpointConflict):
            await checkpoints.restore(str(tmp_path), "again")
        assert [message["do"] for message in messages] == ["go_back", "cancel"]
        engine._take({"id": messages[0]["id"], "error": "Stopped."})
        await asyncio.sleep(0)
        assert not checkpoints.is_restoring(str(tmp_path))
        assert not engine._open
        await engine.close()


def test_restore_receipt_binds_live_bytes_even_after_final_guard(tmp_path, monkeypatch):
    from urllib.parse import urlencode
    from test_sure import see, yes

    repo = make_repo(tmp_path / "repo")
    file = repo / "a.txt"
    with _mac_client(tmp_path) as client:
        client.post("/api/sessions", json={"workspace_path": str(repo)})
        query = urlencode({"path": str(repo)})
        saved = client.post(f"/api/project/checkpoints?{query}", json={}).json()
        path = f"/api/project/checkpoints/{saved['id']}/restore?{query}"
        body = {"files": ["a.txt"]}
        file.write_text("first")
        review = see(client, "POST", path, body)
        manager = client.app.state.work.checkpoints
        original = manager._ensure_idle

        async def edit_after_guard(root):
            await original(root)
            file.write_text("other")

        monkeypatch.setattr(manager, "_ensure_idle", edit_after_guard)
        reply = client.post(path, json=body, headers=yes(review))
        assert reply.status_code == 409, reply.text
        assert file.read_text() == "other"
        fresh = reply.json()["sure"]
        assert fresh["code"] != review["code"]
        monkeypatch.setattr(manager, "_ensure_idle", original)
        assert client.post(path, json=body, headers=yes(fresh)).status_code == 200


@needs_engine
def test_chosen_ignored(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text("cache/\n.env\n*.key\n")
    (repo / "cache").mkdir()
    file = repo / "cache" / "a file"
    file.write_text("one")
    (repo / "cache" / "link").symlink_to(file)
    (repo / ".env").write_text("PRIVATE=example")
    path = "/api/project/checkpoints"
    params = {"path": str(repo)}
    with _mac_client(tmp_path) as client:
        for name in [".env", "secret.key", "/a", "../a", "cache/link", "cache", "a.txt", "cache/../a"]:
            response = client.post(path, params=params, json={"ignored": [name]})
            assert response.status_code == 409, (name, response.text)
        chosen = ["cache/a file", "cache/missing"]
        response = client.post(path, params=params, json={"ignored": chosen})
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved["ignored"] == ["cache/a file"]
        assert client.get("/api/project", params=params).json()["checkpoint_ignored"] == chosen
        assert client.post(path, params=params, json={}).json()["ignored"] == ["cache/a file"]
        file.write_text("two")
        base = f"{path}/{saved['id']}"
        preview = client.post(f"{base}/preview", params=params, json={}).json()
        assert preview["changes"] == [{"path": "cache/a file", "kind": "changed"}]
        assert preview["cannot_restore"] == ["cache/missing"]
        restore = client.post(f"{base}/restore", params=params, json={"files": ["cache/a file"]})
        assert restore.status_code == 200, restore.text
        assert file.read_text() == "one"
        before = restore.json()["before"]["id"]
        undo = client.post(f"{path}/{before}/restore", params=params, json={"is_undo": True})
        assert undo.status_code == 200, undo.text
        assert file.read_text() == "two"
        assert client.post(path, params=params, json={"ignored": []}).json()["ignored"] == []
        assert client.post(path, params=params, json={}).json()["ignored"] == []
