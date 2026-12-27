"""Storage actions stay on the Mac and keep history intact."""

import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient
from office import client, git, make_repo, own_surroundings
from test_local_service import Make, make
from test_packing import example
from test_sure import CURRENT, see, session, yes

from hypergravity_server import storage


def test_checkpoints(client: TestClient, tmp_path: Path) -> None:
    root = make_repo(tmp_path / "project")
    session(client, root)
    (root / "a.txt").write_text("keep this")
    git(root, "add", "a.txt")
    tree = git(root, "write-tree")
    commit = git(root, "commit-tree", tree, "-p", "HEAD", "-m", "Saved")
    ref = "refs/deckel/checkpoints/one"
    git(root, "update-ref", ref, commit)
    reply = client.get("/api/storage")
    assert reply.is_success, reply.text
    report = reply.json()
    assert report["conversations"] > 0
    assert report["projects"][0]["checkpoints"] > 0
    body = {"kind": "checkpoints", "path": str(root)}
    assert client.post("/api/storage", json=body).status_code == 409
    assert client.post("/api/storage", json={"kind": "kept"}).status_code == 409
    assert client.post("/api/storage", json=dict(body, path=str(tmp_path), confirm=True)).status_code == 409
    request = dict(body, confirm=True)
    assert client.post("/api/storage", json=request).status_code == 409
    assert client.post("/api/storage", json=request, headers=CURRENT).status_code == 409
    view = see(client, "POST", "/api/storage", request)
    assert str(root) in view["title"]
    assert client.post("/api/storage", json=request, headers=yes(view)).is_success
    assert see(client, "POST", "/api/storage", {"kind": "kept", "confirm": True})["destructive"]
    assert git(root, "show", f"{ref}:a.txt") == "keep this"
    assert git(root, "show", ":a.txt") == "keep this"


async def test_compact_old_file(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA auto_vacuum=NONE")
        conn.execute("CREATE TABLE old(id INTEGER)")
    db = await example(path)
    messages = await db.list_messages("old")
    size = path.stat().st_size
    storage.packing.batch(path, 0)
    storage.compact_legacy(db)
    assert path.stat().st_size < size
    assert await db.list_messages("old") == messages
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA auto_vacuum").fetchone() == (2,)


async def test_clear_kept(make: Make, tmp_path: Path) -> None:
    models = make()
    file = tmp_path / "state"
    file.write_bytes(b"data")
    assert models.kept.take(file, "one", "conversation", 1000)
    assert models.kept.size() > 0
    await models.clear_kept()
    assert models.kept.size() == 0
