"""Tests for reading wiring, `/changes` extensions, canonical parts, partial commits, and fine marks."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from office import Asks, Office, client, desk, git, make_repo, needs_engine, office, own_surroundings, put  # noqa: F401

from hypergravity_server import git_work, words, work_review
from hypergravity_server.db import Database, utc_now
from hypergravity_server.engine import Engine, EngineProblem
from hypergravity_server.files.hiding import looks_secret
from hypergravity_server.files.net import Nets
from hypergravity_server.models import Asked, LastRun, SessionSummary, WorkLanding
from hypergravity_server.projects import Projects
from hypergravity_server.reading import Fact, Folded, Place, Reading, Touch
from hypergravity_server.reading import revisions as reading_revisions
from hypergravity_server.work import ChangeReview, Facts, GuardFinding, Landed, ReadFirst, WorkRecord
from hypergravity_server.work_keeper import WorkKeeper


class _StubAgent(Asks):
    def __init__(self, db: Database, nets: Nets | None = None) -> None:
        self.db = db
        self.nets = nets or Nets()
        self.broadcaster = type(
            "B",
            (),
            {"on_event": None, "has_listeners": lambda self, sid: False, "broadcast": AsyncMock()},
        )()
        self.approvals = type("Approvals", (), {"register": lambda self, approval, *, run_id: None})()
        self.keeper: WorkKeeper | None = None
        self.agents = type("A", (), {"infos": lambda self: []})()

    def is_running(self, session_id: str) -> bool:
        return False

    def with_status(self, session: SessionSummary) -> SessionSummary:
        return session

    async def resolve_approval(
        self, approval_id: str, decision: str, *, expected_session_id: str | None = None
    ) -> Any:
        return None

    async def handle_user_message(
        self, session_id: str, content: str, images: Any = None, *, asked: Asked | None = None
    ) -> None:
        pass


async def test_look_now_caches_scopes_and_scrubs_read_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    secret = "sk-live-read-first-9988776655"
    (repo / ".gitignore").write_text(".env\n")
    (repo / "app.py").write_text("def run():\n    return 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add app")
    start = git(repo, "rev-parse", "HEAD")

    (repo / ".env").write_text(f"API_KEY={secret}\n")
    (repo / "app.py").write_text(f"def run():\n    return 2\n")
    git(repo, "add", "app.py")
    head_tree = git(repo, "write-tree")
    git(repo, "reset", "-q")

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    nets = Nets()
    events: list[str] = []
    orig_begin = nets.begin

    async def spy_begin(session_id: str, *folders: str) -> None:
        events.append(f"begin:{session_id}")
        await orig_begin(session_id, *folders)

    scrubbed_inputs: list[str] = []
    orig_out_of = nets.out_of

    def spy_out_of(session_id: str, thing: Any, key: str = "") -> Any:
        if isinstance(thing, str):
            events.append("scrub")
            scrubbed_inputs.append(thing)
        return orig_out_of(session_id, thing, key)

    nets.begin = spy_begin  # type: ignore[method-assign]
    nets.out_of = spy_out_of  # type: ignore[method-assign]

    agent = _StubAgent(db, nets)
    keeper = WorkKeeper(agent, Engine(), projects)  # type: ignore[arg-type]
    monkeypatch.setattr(keeper._engine, "_program", Path("/bin/true"))

    current_tree = [head_tree]

    async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
        return {
            "is_repo": True,
            "root": str(repo),
            "project": str(repo),
            "branch": "main",
            "is_own_folder": False,
            "target": "main",
            "base": start,
            "tree": current_tree[0],
            "files": [{"path": "app.py", "kind": "changed", "added": 1, "removed": 1, "committed": False}],
            "more_files": 0,
            "added": 1,
            "removed": 1,
            "open_files": 1,
            "commits": 0,
            "ahead": 0,
            "behind": 0,
            "results": [],
            "landed": {"state": "open", "lines": 1, "missing": 0, "changed": 0, "is_complete": True},
        }

    monkeypatch.setattr(keeper._engine, "ask", fake_ask)

    calls: list[dict[str, Any]] = []

    def fake_read_first(
        project: Path,
        base: str,
        head: str,
        covered: Any = None,
        most: int = 40,
        only: Any = None,
        ignore: Any = None,
    ) -> Reading:
        calls.append({"project": project, "base": base, "head": head, "only": only, "ignore": ignore})
        return Reading(
            total=2,
            places=(
                Place(
                    "app.py", 2, 2, f"place {secret}",
                    (Fact(f"fact {secret}", 20),), 20, "head",
                ),
            ),
            folded=(Folded("app.py", 1, "moved", f"detail {secret}"),),
            touches=(Touch("interface", "app.py", 1, f"touch {secret}", (f"caller.py:3 {secret}",)),),
        )

    monkeypatch.setattr(work_review, "read_first", fake_read_first)

    try:
        session = await db.create_session(title="ReadFirst", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.start = start
        record.is_copy = False
        record.touched = ["app.py"]

        # Shared folder passes only=record.touched, ignore=looks_secret, begins net first, and scrubs all 5 fields.
        await keeper.look(session.id)
        assert len(calls) == 1
        assert calls[0]["only"] == ["app.py"]
        assert calls[0]["ignore"] is looks_secret
        assert events.index(f"begin:{session.id}") < events.index("scrub")
        for expected in (
            "place (hidden: API_KEY)",
            "fact (hidden: API_KEY)",
            "detail (hidden: API_KEY)",
            "touch (hidden: API_KEY)",
            "caller.py:3 (hidden: API_KEY)",
        ):
            assert expected in scrubbed_inputs

        rf = record.read_first
        assert rf is not None and rf.base == start and rf.tree == head_tree
        assert secret not in rf.model_dump_json()
        assert "(hidden: API_KEY)" in rf.places[0].reason
        assert "(hidden: API_KEY)" in rf.places[0].facts[0].reason
        assert "(hidden: API_KEY)" in rf.folded[0].detail
        assert "(hidden: API_KEY)" in rf.touches[0].detail
        assert "(hidden: API_KEY)" in rf.touches[0].callers[0]
        assert secret not in (await db.load_work())[session.id]

        # Same (base, tree) hits cache and skips calling read_first again.
        await keeper.look(session.id)
        assert len(calls) == 1

        # Copy passes only=None, skips re-calling nets.begin for a known session, and still scrubs new secrets.
        record.is_copy = True
        record.read_first = None
        begin_count = sum(1 for item in events if item.startswith("begin:"))
        await keeper.look(session.id)
        assert len(calls) == 2 and calls[1]["only"] is None and calls[1]["ignore"] is looks_secret
        assert sum(1 for item in events if item.startswith("begin:")) == begin_count
        assert record.read_first is not None and secret not in record.read_first.model_dump_json()

        # Shared folder with empty touched skips read_first and clears cached entry.
        record.is_copy = False
        record.touched = []
        await keeper.look(session.id)
        assert len(calls) == 2 and record.read_first is None

        # Unborn base skips read_first.
        record.is_copy = True
        record.start = ""
        async def fake_ask_unborn(what: str, **given: Any) -> dict[str, Any]:
            ans = await fake_ask(what, **given)
            ans["base"] = None
            return ans

        monkeypatch.setattr(keeper._engine, "ask", fake_ask_unborn)
        await keeper.look(session.id)
        assert len(calls) == 2 and record.read_first is None
    finally:
        await keeper.close()


@needs_engine
def test_changes_extensions_ignore_space_and_review_staleness(
    client: TestClient, tmp_path: Path
) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(".env\n")
    (repo / "code.py").write_text("a = 1\nb = 2\n" + "".join(f"x{i} = {i}\n" for i in range(10)) + "z = 9\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add code")

    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    base = f"/api/sessions/{sid}"

    (copy / ".env").write_text("API_KEY=sk-live-secret-112233\n")
    (copy / "code.py").write_text("a=1\nb = 2\n" + "".join(f"x{i} = {i}\n" for i in range(10)) + "z = 10\n")

    app = client.app  # type: ignore[attr-defined]
    assert client.portal is not None
    client.portal.call(app.state.work.look, sid)
    record = app.state.work.record_of(sid)
    assert record is not None and record.facts is not None and record.facts.tree
    tree = record.facts.tree

    record.guard_tree = tree
    record.guard_findings = [
        GuardFinding(
            id="g1", path="code.py", name="test_a", kind="always_true", clear=False,
            before="assert x", after="assert True", before_line=1, after_line=1, fact="Weakened check.",
        )
    ]
    record.review = ChangeReview(state="done", agent_id="claude", tree="other-tree", is_stale=False, summary="Old note.")

    comment = client.post(
        f"{base}/comments",
        json={"path": "code.py", "line": 13, "side": "new", "excerpt": "z = 10", "body": "Check value"},
    ).json()

    normal = client.get(f"{base}/changes").json()
    assert normal["tree"] == tree
    assert [f["id"] for f in normal["guard_findings"]] == ["g1"]
    assert normal["read_first"] is not None and normal["read_first"]["total"] >= 2
    assert normal["review"]["is_stale"] is True
    assert [c["id"] for c in normal["comments"]] == [comment["id"]]

    by_path = {entry["path"]: entry for entry in normal["files"]}
    assert by_path["code.py"]["is_own"] is True
    assert by_path["code.py"]["content_hash"]
    assert by_path["code.py"]["is_fine"] is False
    assert len(by_path["code.py"]["parts"]) == 2
    assert all(p["excluded"] is False for p in by_path["code.py"]["parts"])
    assert "-a = 1" in by_path["code.py"]["diff"]

    # ignore_space=true hides whitespace hunk in diff while keeping identical canonical part IDs.
    compact = client.get(f"{base}/changes", params={"ignore_space": "true"}).json()
    compact_code = next(entry for entry in compact["files"] if entry["path"] == "code.py")
    assert "-a = 1" not in compact_code["diff"]
    assert "+z = 10" in compact_code["diff"]
    assert [p["id"] for p in compact_code["parts"]] == [p["id"] for p in by_path["code.py"]["parts"]]

    # Shifting lines above the bottom hunk preserves its canonical part_id and refreshes tree metadata.
    (copy / "code.py").write_text("header = 0\n" + (copy / "code.py").read_text())
    shifted = client.get(f"{base}/changes").json()
    shifted_code = next(entry for entry in shifted["files"] if entry["path"] == "code.py")
    assert shifted_code["parts"][-1]["id"] == by_path["code.py"]["parts"][-1]["id"]
    assert shifted["tree"] is not None and shifted["tree"] != tree
    assert shifted["guard_findings"] == []
    assert shifted["read_first"] is not None and shifted["read_first"]["tree"] == shifted["tree"]
    assert shifted["review"]["is_stale"] is True

    # Pre-edit review tree stays stale after code.py changed on disk.
    record.review = ChangeReview(state="done", agent_id="claude", tree=tree, is_stale=False, summary="Old.")
    stale_after_edit = client.get(f"{base}/changes").json()
    assert stale_after_edit["review"]["is_stale"] is True

    # Review matching the live tree is not stale.
    live_tree = shifted["tree"]
    record.review = ChangeReview(state="done", agent_id="claude", tree=live_tree, is_stale=False, summary="Current.")
    fresh = client.get(f"{base}/changes").json()
    assert fresh["review"]["is_stale"] is False

    # Failed tree refresh marks review stale and omits guard_findings and read_first.
    orig_look = app.state.work.look

    async def fail_look(*args: Any, **kwargs: Any) -> None:
        return None

    app.state.work.look = fail_look
    try:
        unverified = client.get(f"{base}/changes").json()
    finally:
        app.state.work.look = orig_look
    assert unverified["tree"] is None
    assert unverified["guard_findings"] == []
    assert unverified["read_first"] is None
    assert unverified["review"]["is_stale"] is True

    # Secret files never expose content hashes or part IDs.
    git(copy, "add", "-f", ".env")
    with_env = client.get(f"{base}/changes").json()
    env_entry = next(entry for entry in with_env["files"] if entry["path"] == ".env")
    assert env_entry["content_hash"] is None and env_entry["is_fine"] is False and env_entry["parts"] == []


def test_fine_marks_single_store_and_offline_reads(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    base = f"/api/sessions/{sid}"
    put(copy, 2, "updated line 2")

    app = client.app  # type: ignore[attr-defined]
    # Simulate offline engine: GET /changes and PUT /fine never block on the engine.
    monkeypatch.setattr(app.state.work._engine, "_program", None)

    changes = client.get(f"{base}/changes").json()
    entry = next(f for f in changes["files"] if f["path"] == "a.txt")
    content_hash = entry["content_hash"]
    assert content_hash and entry["is_fine"] is False and entry["parts"] == []

    marked = client.put(f"{base}/fine", json={"path": "a.txt", "content_hash": content_hash, "fine": True})
    assert marked.status_code == 200
    assert marked.json() == {"path": "a.txt", "is_fine": True, "content_hash": content_hash}
    record = app.state.work.record_of(sid)
    assert record is not None and record.fine_marks == {"a.txt": content_hash}

    again = client.get(f"{base}/changes").json()
    assert next(f for f in again["files"] if f["path"] == "a.txt")["is_fine"] is True

    # Editing the file invalidates fine and causes PUT /fine with the stale hash to return 409.
    put(copy, 2, "updated again")
    after_edit = client.get(f"{base}/changes").json()
    new_entry = next(f for f in after_edit["files"] if f["path"] == "a.txt")
    assert new_entry["is_fine"] is False and new_entry["content_hash"] != content_hash

    stale = client.put(f"{base}/fine", json={"path": "a.txt", "content_hash": content_hash, "fine": True})
    assert stale.status_code == 409 and stale.json()["detail"] == words.NOT_FINE_CHANGED

    # Unmarking with the current hash clears it.
    client.put(f"{base}/fine", json={"path": "a.txt", "content_hash": new_entry["content_hash"], "fine": True})
    cleared = client.put(f"{base}/fine", json={"path": "a.txt", "content_hash": new_entry["content_hash"], "fine": False})
    assert cleared.status_code == 200 and cleared.json()["is_fine"] is False
    assert record.fine_marks == {}


@needs_engine
def test_parts_undo_saves_snapshot_and_restores(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    base = f"/api/sessions/{sid}"

    put(copy, 2, "first edit")
    put(copy, 18, "second edit")
    changes = client.get(f"{base}/changes").json()
    entry = next(f for f in changes["files"] if f["path"] == "a.txt")
    assert len(entry["parts"]) == 2
    first_part = entry["parts"][0]
    content_hash = entry["content_hash"]

    # Wrong expected_hash returns 409 without touching the file.
    bad = client.post(
        f"{base}/parts/undo",
        json={"path": "a.txt", "part_id": first_part["id"], "expected_hash": "0" * 64},
    )
    assert bad.status_code == 409 and bad.json()["detail"] == words.PART_CHANGED
    assert "first edit" in (copy / "a.txt").read_text()

    undone = client.post(
        f"{base}/parts/undo",
        json={"path": "a.txt", "part_id": first_part["id"], "expected_hash": content_hash},
    )
    assert undone.status_code == 200
    payload = undone.json()
    undo_ref = payload["undo_ref"]
    assert re.fullmatch(r"part-[0-9a-f]{12}", undo_ref)
    assert payload["work"] is not None
    assert len(payload["files"][0]["parts"]) == 1

    text = (copy / "a.txt").read_text()
    assert "line 2" in text and "first edit" not in text and "second edit" in text

    # The saved part-{undo_id} snapshot restores through the existing /restore route.
    restored = client.post(f"{base}/restore", json={"message_id": undo_ref})
    assert restored.status_code == 200
    assert "first edit" in (copy / "a.txt").read_text()
    assert "second edit" in (copy / "a.txt").read_text()


@needs_engine
def test_lost_reply_after_discard_keeps_the_only_copy_of_an_edit(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    sid, copy = made["id"], Path(made["workspace_path"])
    base = f"/api/sessions/{sid}"
    put(copy, 2, "unsaved edit")
    entry = next(f for f in client.get(f"{base}/changes").json()["files"] if f["path"] == "a.txt")
    engine = client.app.state.work._engine  # type: ignore[attr-defined]
    ask = engine.ask

    async def lose_reply(what: str, **given: Any) -> dict[str, Any]:
        result = await ask(what, **given)
        if what == "undo_part":
            raise EngineProblem("The engine stopped.")
        return result

    monkeypatch.setattr(engine, "ask", lose_reply)
    response = client.post(
        f"{base}/parts/undo",
        json={"path": "a.txt", "part_id": entry["parts"][0]["id"], "expected_hash": entry["content_hash"]},
    )
    assert response.status_code == 409
    assert "unsaved edit" not in (copy / "a.txt").read_text()
    saved = git(repo, "for-each-ref", "--format=%(refname)", f"refs/hypergravity/{sid}/part-*")
    assert saved and "unsaved edit" in git(repo, "show", f"{saved}:a.txt")
    undo_ref = saved.rsplit("/", 1)[-1]
    assert undo_ref in response.json()["detail"]
    assert client.post(f"{base}/restore", json={"message_id": undo_ref}).status_code == 200
    assert "unsaved edit" in (copy / "a.txt").read_text()


@needs_engine
def test_parts_include_partial_commit_and_temp_index(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    # Shared-folder session with an unrelated staged file and an unrelated unstaged file.
    (repo / "staged.txt").write_text("keep staged\n")
    git(repo, "add", "staged.txt")
    (repo / "b.txt").write_text("other work\n")
    put(repo, 2, "keep hunk")
    put(repo, 18, "leave out hunk")

    made = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    sid = made["id"]
    base = f"/api/sessions/{sid}"
    app = client.app  # type: ignore[attr-defined]
    record = app.state.work.record_of(sid)
    assert record is not None
    record.touched = ["a.txt"]

    changes = client.get(f"{base}/changes").json()
    entry = next(f for f in changes["files"] if f["path"] == "a.txt")
    assert len(entry["parts"]) == 2
    keep_part, drop_part = entry["parts"]

    missing = client.patch(f"{base}/parts/include", json={"path": "a.txt", "part_id": "nonexistent", "included": False})
    assert missing.status_code == 409 and missing.json()["detail"] == words.PART_NOT_FOUND

    excluded = client.patch(f"{base}/parts/include", json={"path": "a.txt", "part_id": drop_part["id"], "included": False})
    assert excluded.status_code == 200
    assert excluded.json() == {"excluded_parts": {"a.txt": [drop_part["id"]]}}

    after_exclude = client.get(f"{base}/changes").json()
    parts_after = next(f for f in after_exclude["files"] if f["path"] == "a.txt")["parts"]
    assert {p["id"]: p["excluded"] for p in parts_after} == {keep_part["id"]: False, drop_part["id"]: True}

    committed = client.post(f"{base}/git/commit", json={"message": "Only first part"})
    assert committed.status_code == 200

    head_text = git(repo, "show", "HEAD:a.txt")
    assert "keep hunk" in head_text and "leave out hunk" not in head_text
    assert "line 18" in head_text
    # Working tree still holds both hunks and the unrelated edit.
    disk_text = (repo / "a.txt").read_text()
    assert "keep hunk" in disk_text and "leave out hunk" in disk_text
    assert (repo / "b.txt").read_text() == "other work\n"
    assert git(repo, "show", "--name-only", "--format=", "HEAD") == "a.txt"
    # Real index still holds only staged.txt.
    assert git(repo, "diff", "--cached", "--name-only") == "staged.txt"

    # Re-including the dropped part clears it cleanly.
    included = client.patch(f"{base}/parts/include", json={"path": "a.txt", "part_id": drop_part["id"], "included": True})
    assert included.status_code == 200 and included.json() == {"excluded_parts": {}}


async def test_git_work_commit_excludes_all_hunks_and_handles_rename(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "old.txt").write_text("".join(f"line {i}\n" for i in range(1, 21)))
    git(repo, "add", "old.txt")
    git(repo, "commit", "-qm", "Add old")

    # Excluding the only hunk of `only` raises NothingToCommit and keeps real index untouched.
    put(repo, 2, "only change")
    part_ids = await git_work.canonical_part_ids(str(repo), "a.txt")
    assert len(part_ids) == 1
    with pytest.raises(git_work.NothingToCommit):
        await git_work.commit(str(repo), "Empty", only=["a.txt"], excluded_parts={"a.txt": list(part_ids)})
    git(repo, "checkout", "--", "a.txt")

    # Renamed file with two modified hunks commits only the included hunk and moves old.txt -> new.txt.
    git(repo, "mv", "old.txt", "new.txt")
    lines = (repo / "new.txt").read_text().splitlines()
    lines[1] = "kept rename edit"
    lines[17] = "dropped rename edit"
    (repo / "new.txt").write_text("\n".join(lines) + "\n")
    diff_files = git_work._parse_unified_diff_bytes(await git_work._canonical_diff_bytes(str(repo), "HEAD"))
    assigned = git_work._assign_part_ids(diff_files)["new.txt"]
    assert len(assigned) == 2
    drop_id = assigned[1][2]
    await git_work.commit(str(repo), "Partial rename", excluded_parts={"new.txt": [drop_id]})
    head_new = git(repo, "show", "HEAD:new.txt")
    assert "kept rename edit" in head_new and "dropped rename edit" not in head_new
    assert "new.txt" in git(repo, "ls-tree", "--name-only", "HEAD").splitlines()
    assert "old.txt" not in git(repo, "ls-tree", "--name-only", "HEAD").splitlines()


async def test_work_lander_aborts_cleanly_on_excluded_parts(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = await office.copy()
    folder = Path(session.workspace_path)
    assert await office.desk.says(session, "hello") == "completed"
    await office.step(
        session,
        "edit_file",
        '{"path": "a.txt"}',
        lambda: (put(folder, 2, "first"), put(folder, 18, "second")),
    )
    await office.until(session, lambda w: w.next is not None and w.next.do == "land")
    part_ids = sorted(await git_work.canonical_part_ids(str(folder), "a.txt"))
    assert len(part_ids) == 2
    await work_review.set_part_included(
        session, path="a.txt", part_id=part_ids[1], included=False, keeper=office.keeper
    )

    commit_calls = 0
    real_commit = git_work.commit

    async def spy_commit(*args: Any, **kwargs: Any) -> str:
        nonlocal commit_calls
        commit_calls += 1
        return await real_commit(*args, **kwargs)

    monkeypatch.setattr(git_work, "commit", spy_commit)
    main_before = git(office.repo, "rev-parse", "main")
    await office.do(session, "land")
    work = await office.until(session, lambda w: w.landing is None and w.why == "not_landed", 20)
    assert commit_calls == 0
    assert work.state == "needs_you"
    assert work.line == words.part_excluded("main", 1, ["a.txt"])
    assert work.next is not None and work.next.do == "land"
    assert [step.do for step in work.also] == ["show_changes"]
    assert git(office.repo, "rev-parse", "main") == main_before
    assert "first" in (folder / "a.txt").read_text() and "second" in (folder / "a.txt").read_text()

    # Re-including the left-out part clears the stale reason and lets landing proceed.
    await work_review.set_part_included(
        session, path="a.txt", part_id=part_ids[1], included=True, keeper=office.keeper
    )
    monkeypatch.setattr(git_work, "commit", real_commit)
    await office.do(session, "land")
    landed = await office.until(session, lambda w: w.landing is None and w.why == "in_main", 20)
    assert landed.state == "done" and landed.why == "in_main"


@pytest.mark.skipif(sys.platform != "win32", reason="How Windows spells names")
def test_names_of_windows_stay_in_the_folder_and_out_of_git(tmp_path: Path) -> None:
    from hypergravity_server.work_keeper import _below
    from hypergravity_server.work_review import ReviewForbidden, clean_rel_path

    (tmp_path / "apps" / "web").mkdir(parents=True)
    assert clean_rel_path(tmp_path, "apps/web/app.py") == clean_rel_path(tmp_path, "apps\\web\\app.py") == "apps/web/app.py"
    for bad in ("..\\a", "apps\\..\\..\\a", "C:\\a", "C:a", "a.py:hidden", "\\a", ".git\\config", ".GIT./config", ".git /config",
                "git~1/config", "apps/.. /a", "apps/.../a"):
        with pytest.raises(ReviewForbidden):
            clean_rel_path(tmp_path, bad)
    root = os.path.realpath(tmp_path)
    assert _below(root, root, "apps\\web\\app.py") == "apps/web/app.py" and _below(root, root, "../a") is None


def test_part_and_fine_routes_reject_invalid_and_secret_paths(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    base = f"/api/sessions/{made['id']}"
    for path in ("../outside", ".git/config", "/etc/passwd", ".env"):
        assert client.post(f"{base}/parts/undo", json={"path": path, "part_id": "p", "expected_hash": "h"}).status_code == 403
        assert client.patch(f"{base}/parts/include", json={"path": path, "part_id": "p", "included": False}).status_code == 403
        assert client.put(f"{base}/fine", json={"path": path, "content_hash": "h", "fine": True}).status_code == 403


async def test_hunkless_rename_with_excluded_part_raises_nothing_to_commit(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "old.txt").write_text("".join(f"line {i}\n" for i in range(1, 21)))
    git(repo, "add", "old.txt")
    git(repo, "commit", "-qm", "Add old")

    git(repo, "mv", "old.txt", "new.txt")
    with pytest.raises(git_work.NothingToCommit):
        await git_work.commit(str(repo), "Pure rename", excluded_parts={"new.txt": ["stale-id"]})
    names = git(repo, "ls-tree", "--name-only", "HEAD").splitlines()
    assert "old.txt" in names and "new.txt" not in names


@needs_engine
def test_undo_earlier_duplicate_hunk_shifts_excluded_id(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    lines = [f"line {i}" for i in range(1, 21)]
    lines[1] = "dup = 1"
    lines[17] = "dup = 1"
    (repo / "a.txt").write_text("\n".join(lines) + "\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "Add duplicate lines")

    made = client.post("/api/sessions", json={"workspace_path": str(repo), "own_copy": True}).json()
    sid = made["id"]
    copy = Path(made["workspace_path"])
    base = f"/api/sessions/{sid}"

    lines[1] = "dup = 2"
    lines[17] = "dup = 2"
    (copy / "a.txt").write_text("\n".join(lines) + "\n")

    changes = client.get(f"{base}/changes").json()
    entry = next(f for f in changes["files"] if f["path"] == "a.txt")
    assert len(entry["parts"]) == 2
    id_0, id_1 = entry["parts"][0]["id"], entry["parts"][1]["id"]

    excluded = client.patch(f"{base}/parts/include", json={"path": "a.txt", "part_id": id_1, "included": False})
    assert excluded.status_code == 200
    assert excluded.json() == {"excluded_parts": {"a.txt": [id_1]}}

    undone = client.post(
        f"{base}/parts/undo",
        json={"path": "a.txt", "part_id": id_0, "expected_hash": entry["content_hash"]},
    )
    assert undone.status_code == 200
    remaining_parts = next(f for f in undone.json()["files"] if f["path"] == "a.txt")["parts"]
    assert len(remaining_parts) == 1
    assert remaining_parts[0]["id"] == id_0
    assert remaining_parts[0]["excluded"] is True

    app = client.app  # type: ignore[attr-defined]
    record = app.state.work.record_of(sid)
    assert record is not None and record.excluded_parts == {"a.txt": [id_0]}


async def test_commit_with_parts_syncs_staged_then_edited_whole_path(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("v0\n")
    (repo / "b.txt").write_text("".join(f"line {i}\n" for i in range(1, 21)))
    git(repo, "add", "a.txt", "b.txt")
    git(repo, "commit", "-qm", "Initial files")

    # MM file: v0 in HEAD, v1 staged, v2 on disk.
    (repo / "a.txt").write_text("v1\n")
    git(repo, "add", "a.txt")
    (repo / "a.txt").write_text("v2\n")

    # AM file: absent in HEAD, v1 staged, v2 on disk.
    (repo / "c.txt").write_text("v1\n")
    git(repo, "add", "c.txt")
    (repo / "c.txt").write_text("v2\n")

    lines = (repo / "b.txt").read_text().splitlines()
    lines[1] = "keep edit"
    lines[17] = "drop edit"
    (repo / "b.txt").write_text("\n".join(lines) + "\n")
    diff_files = git_work._parse_unified_diff_bytes(await git_work._canonical_diff_bytes(str(repo), "HEAD"))
    drop_id = git_work._assign_part_ids(diff_files)["b.txt"][1][2]

    await git_work.commit(str(repo), "Mixed whole and partial", excluded_parts={"b.txt": [drop_id]})
    assert git(repo, "show", "HEAD:a.txt") == "v2"
    assert git(repo, "show", "HEAD:c.txt") == "v2"
    assert git(repo, "diff", "--cached", "--name-only") == ""


async def test_look_now_preserves_guard_update_when_facts_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "test_a.py").write_text("def test_x():\n    assert 1 == 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add test")
    start = git(repo, "rev-parse", "HEAD")
    head_tree = git(repo, "rev-parse", "HEAD^{tree}")

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    keeper = WorkKeeper(_StubAgent(db), Engine(), projects)  # type: ignore[arg-type]
    monkeypatch.setattr(keeper._engine, "_program", Path("/bin/true"))

    async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
        return {
            "is_repo": True,
            "root": str(repo),
            "project": str(repo),
            "branch": "main",
            "is_own_folder": True,
            "target": "main",
            "base": start,
            "tree": head_tree,
            "files": [],
            "more_files": 0,
            "added": 0,
            "removed": 0,
            "open_files": 0,
            "commits": 0,
            "ahead": 0,
            "behind": 0,
            "results": [],
            "landed": {"state": "open", "lines": 0, "missing": 0, "changed": 0, "is_complete": True},
        }

    finding = GuardFinding(
        id="g1",
        path="test_a.py",
        name="test_x",
        kind="always_true",
        clear=True,
        before="assert a",
        after="assert True",
        before_line=2,
        after_line=2,
        fact="Weakened check.",
    )

    monkeypatch.setattr(keeper._engine, "ask", fake_ask)

    try:
        session = await db.create_session(title="GuardRace", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.start = start
        record.is_copy = True
        record.facts = Facts(is_repo=True, tree="old-tree")

        async def fake_guard(*args: Any, **kwargs: Any) -> list[GuardFinding]:
            return [finding]

        async def fake_rf(*args: Any, **kwargs: Any) -> ReadFirst:
            record.facts = Facts(is_repo=True, tree=head_tree, branch="main")
            return ReadFirst(base=start, tree=head_tree, total=1)

        monkeypatch.setattr(keeper.checker, "compute_guard", fake_guard)
        monkeypatch.setattr(keeper, "compute_read_first", fake_rf)

        await keeper.look(session.id, run_guard=True)
        assert record.guard_tree == head_tree
        assert [item.id for item in record.guard_findings] == ["g1"]
        assert record.read_first is not None and record.read_first.tree == head_tree
        saved = json.loads((await db.load_work())[session.id])
        assert saved["guard_tree"] == head_tree
        assert [item["id"] for item in saved["guard_findings"]] == ["g1"]
    finally:
        await keeper.close()


async def test_partial_commit_with_only_keeps_rename_source_outside_only(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    original = "".join(f"line {i}\n" for i in range(1, 21))
    (repo / "old.txt").write_text(original)
    git(repo, "add", "old.txt")
    git(repo, "commit", "-qm", "Add old")

    git(repo, "rm", "-q", "old.txt")
    lines = original.splitlines()
    lines[1] = "kept edit"
    lines[17] = "dropped edit"
    (repo / "new.txt").write_text("\n".join(lines) + "\n")
    git(repo, "add", "new.txt")

    diff_files = git_work._parse_unified_diff_bytes(await git_work._canonical_diff_bytes(str(repo), "HEAD"))
    assigned = git_work._assign_part_ids(diff_files)["new.txt"]
    assert assigned[0][0].status == "R" and assigned[0][0].old_path == "old.txt"
    drop_id = assigned[1][2]

    await git_work.commit(str(repo), "Only new file", only=["new.txt"], excluded_parts={"new.txt": [drop_id]})
    head_files = git(repo, "ls-tree", "--name-only", "HEAD").splitlines()
    assert "old.txt" in head_files and "new.txt" in head_files
    assert git(repo, "show", "HEAD:old.txt") == original.rstrip("\n")
    head_new = git(repo, "show", "HEAD:new.txt")
    assert "kept edit" in head_new and "dropped edit" not in head_new
    assert "old.txt" in git(repo, "diff", "--cached", "--name-only").splitlines()


async def test_git_path_field_preserves_utf8_when_quoted(tmp_path: Path) -> None:
    assert git_work._git_path_field("b", "café\t.txt") == '"b/café\\t.txt"'

    repo = make_repo(tmp_path / "repo")
    name = "café.txt" if sys.platform == "win32" else "café\t.txt"  # No file there can have a tab in its name.
    (repo / name).write_text("hello\n")
    parsed = git_work._untracked_diff_file(str(repo), name)
    assert parsed is not None and parsed.path == name
    assert "Ã©" not in parsed.path

    expected_id = git_work._part_id(git_work._part_key(name, (), ("hello",)), 0)
    assert await git_work.canonical_part_ids(str(repo), name) == {expected_id}

    rename_entry = git_work._ParsedDiffFile(
        path="thé\t.txt",
        old_path="café\t.txt",
        status="R",
        header_lines=['rename from "café\\t.txt"', 'rename to "thé\\t.txt"'],
        hunks=[],
    )
    patch_text = git_work._build_hunk_patch(rename_entry, []).decode("utf-8")
    assert '--- "a/café\\t.txt"\t' in patch_text
    assert '+++ "b/thé\\t.txt"\t' in patch_text
    assert "Ã©" not in patch_text


def test_undo_part_blocks_when_sibling_session_running(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    put(repo, 2, "changed")
    first = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    second = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    app = client.app  # type: ignore[attr-defined]
    monkeypatch.setattr(app.state.agent, "is_running", lambda sid: sid == second["id"])

    content_hash = work_review.file_content_hash(repo, "a.txt")
    blocked = client.post(
        f"/api/sessions/{first['id']}/parts/undo",
        json={"path": "a.txt", "part_id": "any", "expected_hash": content_hash},
    )
    assert blocked.status_code == 409
    assert second["title"] in blocked.json()["detail"]
    assert "changed" in (repo / "a.txt").read_text()
    assert git(repo, "for-each-ref", f"refs/hypergravity/{first['id']}") == ""


async def test_run_read_first_keeps_scratch_until_worker_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    base = git(repo, "rev-parse", "HEAD")
    put(repo, 2, "ephemeral edit")

    # Build a tree OID in a temporary object store so it is absent from `.git/objects`.
    with tempfile.TemporaryDirectory(prefix="hg-seed-") as seed:
        objects = os.path.join(seed, "objects")
        os.makedirs(os.path.join(objects, "info"))
        (Path(objects) / "info" / "alternates").write_text(f"{repo / '.git' / 'objects'}\n")
        index_path = os.path.join(seed, "index")
        shutil.copy2(repo / ".git" / "index", index_path)
        env = {**os.environ, "GIT_OBJECT_DIRECTORY": objects, "GIT_INDEX_FILE": index_path}
        subprocess.run(["git", "add", "-u"], cwd=repo, env=env, check=True)
        head = subprocess.run(
            ["git", "write-tree"], cwd=repo, env=env, check=True, capture_output=True, text=True
        ).stdout.strip()

    entered = threading.Event()
    release = threading.Event()
    seen_objects: list[str] = []
    dir_on_exit: list[bool] = []

    def slow_read_first(
        project: Path,
        base_ref: str,
        head_ref: str,
        covered: Any = None,
        most: int = 40,
        only: Any = None,
        ignore: Any = None,
    ) -> Reading:
        extra = reading_revisions._EXTRA_ENV.get()
        assert extra is not None and "GIT_OBJECT_DIRECTORY" in extra
        objects_dir = extra["GIT_OBJECT_DIRECTORY"]
        seen_objects.append(objects_dir)
        entered.set()
        release.wait(5)
        dir_on_exit.append(os.path.isdir(objects_dir))
        return Reading()

    monkeypatch.setattr(work_review, "read_first", slow_read_first)

    task = asyncio.create_task(work_review.run_read_first(repo, base, head))
    assert await asyncio.to_thread(entered.wait, 5)
    scratch = os.path.dirname(seen_objects[0])
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert os.path.isdir(scratch)
    assert os.path.isdir(seen_objects[0])

    release.set()
    for _ in range(100):
        if not os.path.exists(scratch):
            break
        await asyncio.sleep(0.02)
    assert not os.path.exists(scratch)
    assert dir_on_exit == [True]


async def test_partial_commit_refused_during_merge(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    git(repo, "checkout", "-qb", "side")
    (repo / "x.py").write_text("x = 1\n")
    (repo / "y.py").write_text("y = 1\n")
    git(repo, "add", "x.py", "y.py")
    git(repo, "commit", "-qm", "Side changes")
    git(repo, "checkout", "-q", "main")
    (repo / "z.txt").write_text("main\n")
    git(repo, "add", "z.txt")
    git(repo, "commit", "-qm", "Main change")

    subprocess.run(["git", "merge", "--no-commit", "--no-ff", "side"], cwd=repo, check=True)
    merge_head = git(repo, "rev-parse", "MERGE_HEAD")
    head_before = git(repo, "rev-parse", "HEAD")

    put(repo, 2, "hunk one")
    put(repo, 18, "hunk two")
    diff_files = git_work._parse_unified_diff_bytes(await git_work._canonical_diff_bytes(str(repo), "HEAD"))
    drop_id = git_work._assign_part_ids(diff_files)["a.txt"][1][2]

    for only in (None, ["a.txt"]):
        with pytest.raises(git_work.GitProblem, match="merge is in progress"):
            await git_work.commit(
                str(repo), "Partial during merge", only=only, excluded_parts={"a.txt": [drop_id]}
            )
    assert git(repo, "rev-parse", "MERGE_HEAD") == merge_head
    assert git(repo, "rev-parse", "HEAD") == head_before
    staged = set(git(repo, "diff", "--cached", "--name-only").splitlines())
    assert {"x.py", "y.py"} <= staged


@needs_engine
def test_commit_shifts_duplicate_excluded_part_ids(client: TestClient, tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    lines = [f"line {i}" for i in range(1, 21)]
    lines[1] = "dup = 1"
    lines[17] = "dup = 1"
    (repo / "a.txt").write_text("\n".join(lines) + "\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "Add duplicate lines")

    made = client.post("/api/sessions", json={"workspace_path": str(repo)}).json()
    sid = made["id"]
    base = f"/api/sessions/{sid}"
    app = client.app  # type: ignore[attr-defined]
    record = app.state.work.record_of(sid)
    assert record is not None

    lines[1] = "dup = 2"
    lines[17] = "dup = 2"
    (repo / "a.txt").write_text("\n".join(lines) + "\n")
    (repo / "b.txt").write_text("other\n")
    record.touched = ["a.txt"]

    changes = client.get(f"{base}/changes").json()
    entry = next(f for f in changes["files"] if f["path"] == "a.txt")
    assert len(entry["parts"]) == 2
    id_0, id_1 = entry["parts"][0]["id"], entry["parts"][1]["id"]

    excluded = client.patch(f"{base}/parts/include", json={"path": "a.txt", "part_id": id_1, "included": False})
    assert excluded.status_code == 200 and excluded.json() == {"excluded_parts": {"a.txt": [id_1]}}

    # Committing a different file leaves a.txt's excluded ID unshifted.
    record.touched = ["b.txt"]
    other_commit = client.post(f"{base}/git/commit", json={"message": "Only b"})
    assert other_commit.status_code == 200
    assert record.excluded_parts == {"a.txt": [id_1]}

    # Committing a.txt commits line 2 and shifts line 18's exclusion from id_1 to id_0.
    record.touched = ["a.txt"]
    committed = client.post(f"{base}/git/commit", json={"message": "First duplicate"})
    assert committed.status_code == 200
    head_lines = git(repo, "show", "HEAD:a.txt").splitlines()
    assert head_lines[1] == "dup = 2" and head_lines[17] == "dup = 1"
    assert record.excluded_parts == {"a.txt": [id_0]}

    after = client.get(f"{base}/changes").json()
    parts_after = next(f for f in after["files"] if f["path"] == "a.txt")["parts"]
    assert len(parts_after) == 1
    assert parts_after[0]["id"] == id_0 and parts_after[0]["excluded"] is True

    again = client.post(f"{base}/git/commit", json={"message": "Should skip excluded"})
    assert again.status_code == 409 and "Nothing to commit" in again.json()["detail"]
    assert git(repo, "show", "HEAD:a.txt").splitlines()[17] == "dup = 1"


async def test_partial_commit_stages_recreated_rename_source(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    original = "".join(f"line {i}\n" for i in range(1, 21))
    (repo / "old.txt").write_text(original)
    git(repo, "add", "old.txt")
    git(repo, "commit", "-qm", "Add old")

    git(repo, "mv", "old.txt", "new.txt")
    lines = original.splitlines()
    lines[1] = "kept edit"
    lines[17] = "dropped edit"
    (repo / "new.txt").write_text("\n".join(lines) + "\n")
    (repo / "old.txt").write_text("recreated\n")

    diff_files = git_work._parse_unified_diff_bytes(await git_work._canonical_diff_bytes(str(repo), "HEAD"))
    drop_id = git_work._assign_part_ids(diff_files)["new.txt"][1][2]
    await git_work.commit(str(repo), "Rename with recreated source", excluded_parts={"new.txt": [drop_id]})

    assert git(repo, "show", "HEAD:old.txt") == "recreated"
    head_new = git(repo, "show", "HEAD:new.txt")
    assert "kept edit" in head_new and "dropped edit" not in head_new
    assert all(not entry.endswith("old.txt") for entry in git(repo, "status", "--porcelain").splitlines())

    # Recreating a secret file at a rename source is still refused.
    (repo / "old.env").write_text(original)
    git(repo, "add", "-f", "old.env")
    git(repo, "commit", "-qm", "Track old.env")
    git(repo, "mv", "old.env", "moved.txt")
    (repo / "moved.txt").write_text("\n".join(lines) + "\n")
    (repo / "old.env").write_text("TOKEN=secret-value\n")
    diff_files = git_work._parse_unified_diff_bytes(await git_work._canonical_diff_bytes(str(repo), "HEAD"))
    drop_id = git_work._assign_part_ids(diff_files)["moved.txt"][1][2]
    with pytest.raises(git_work.LooksSecret):
        await git_work.commit(str(repo), "Should refuse secret", excluded_parts={"moved.txt": [drop_id]})


def _may_run(repo: Path, name: str) -> None:
    os.chmod(repo / name, 0o755)
    if sys.platform == "win32":
        git(repo, "update-index", "--chmod=+x", name)  # Only Git keeps that there.


async def test_partial_commit_preserves_file_mode_changes(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "repo")
    body = "".join(f"echo {i}\n" for i in range(1, 21))
    (repo / "run.sh").write_text(body)
    (repo / "old.sh").write_text(body)
    git(repo, "add", "run.sh", "old.sh")
    git(repo, "commit", "-qm", "Add scripts")

    lines = body.splitlines()
    lines[1] = "echo kept"
    lines[17] = "echo dropped"
    (repo / "run.sh").write_text("\n".join(lines) + "\n")
    _may_run(repo, "run.sh")
    diff_files = git_work._parse_unified_diff_bytes(await git_work._canonical_diff_bytes(str(repo), "HEAD"))
    drop_id = git_work._assign_part_ids(diff_files)["run.sh"][1][2]
    await git_work.commit(str(repo), "Executable partial edit", excluded_parts={"run.sh": [drop_id]})
    assert git(repo, "ls-tree", "HEAD", "run.sh").startswith("100755 ")
    head_run = git(repo, "show", "HEAD:run.sh")
    assert "echo kept" in head_run and "echo dropped" not in head_run

    git(repo, "mv", "old.sh", "new.sh")
    (repo / "new.sh").write_text("\n".join(lines) + "\n")
    _may_run(repo, "new.sh")
    diff_files = git_work._parse_unified_diff_bytes(await git_work._canonical_diff_bytes(str(repo), "HEAD"))
    drop_id = git_work._assign_part_ids(diff_files)["new.sh"][1][2]
    await git_work.commit(str(repo), "Executable partial rename", excluded_parts={"new.sh": [drop_id]})
    assert git(repo, "ls-tree", "HEAD", "new.sh").startswith("100755 ")
    head_new = git(repo, "show", "HEAD:new.sh")
    assert "echo kept" in head_new and "echo dropped" not in head_new


async def test_set_part_included_rejected_while_landing_and_rechecked_before_merge(
    office: Office, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = await office.copy()
    folder = Path(session.workspace_path)
    assert await office.desk.says(session, "hello") == "completed"
    await office.step(
        session,
        "edit_file",
        '{"path": "a.txt"}',
        lambda: (put(folder, 2, "first"), put(folder, 18, "second")),
    )
    await office.until(session, lambda w: w.next is not None and w.next.do == "land")
    part_ids = sorted(await git_work.canonical_part_ids(str(folder), "a.txt"))
    assert len(part_ids) == 2

    # Leaving out a part is refused while landing is already active.
    live = office.keeper.live(session.id)
    live.landing = WorkLanding(step="compare", line="Comparing with main")
    with pytest.raises(work_review.ReviewConflict, match=words.PART_LANDING_IN_PROGRESS):
        await work_review.set_part_included(
            session, path="a.txt", part_id=part_ids[1], included=False, keeper=office.keeper
        )
    live.landing = None

    # Starting landing while parts lookup awaits also refuses the exclusion without mutating state.
    orig_ask = office.keeper._engine.ask

    async def start_land_during_parts(what: str, **given: Any) -> dict[str, Any]:
        result = await orig_ask(what, **given)
        if what == "parts":
            live.landing = WorkLanding(step="commit", line="Committing")
        return result

    monkeypatch.setattr(office.keeper._engine, "ask", start_land_during_parts)
    with pytest.raises(work_review.ReviewConflict, match=words.PART_LANDING_IN_PROGRESS):
        await work_review.set_part_included(
            session, path="a.txt", part_id=part_ids[1], included=False, keeper=office.keeper
        )
    monkeypatch.setattr(office.keeper._engine, "ask", orig_ask)
    live.landing = None
    record = office.keeper.record_of(session.id)
    assert record is not None and record.excluded_parts == {}

    # If excluded_parts becomes non-empty before put_into, WorkLander aborts without moving main.
    orig_checked = office.keeper.lander._checked

    async def exclude_during_checked(entry: Any, facts: Any) -> Any:
        result = await orig_checked(entry, facts)
        assert record is not None
        record.excluded_parts = {"a.txt": [part_ids[1]]}
        return result

    monkeypatch.setattr(office.keeper.lander, "_checked", exclude_during_checked)
    main_before = git(office.repo, "rev-parse", "main")
    await office.do(session, "land")
    work = await office.until(session, lambda w: w.landing is None and w.why == "not_landed")
    assert work.line == words.part_excluded("main", 1, ["a.txt"])
    assert git(office.repo, "rev-parse", "main") == main_before


async def test_look_now_keeps_facts_and_guard_when_touched_changes_during_read_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = make_repo(tmp_path / "repo")
    (repo / "test_a.py").write_text("def test_x():\n    assert 1 == 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Add test")
    start = git(repo, "rev-parse", "HEAD")
    head_tree = git(repo, "rev-parse", "HEAD^{tree}")

    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()
    keeper = WorkKeeper(_StubAgent(db), Engine(), projects)  # type: ignore[arg-type]
    monkeypatch.setattr(keeper._engine, "_program", Path("/bin/true"))

    async def fake_ask(what: str, **given: Any) -> dict[str, Any]:
        return {
            "is_repo": True,
            "root": str(repo),
            "project": str(repo),
            "branch": "main",
            "is_own_folder": False,
            "target": "main",
            "base": start,
            "tree": head_tree,
            "files": [{"path": "test_a.py", "kind": "changed", "added": 1, "removed": 1, "committed": False}],
            "more_files": 0,
            "added": 1,
            "removed": 1,
            "open_files": 1,
            "commits": 0,
            "ahead": 0,
            "behind": 0,
            "results": [],
            "landed": {"state": "open", "lines": 1, "missing": 0, "changed": 0, "is_complete": True},
        }

    finding = GuardFinding(
        id="g1",
        path="test_a.py",
        name="test_x",
        kind="always_true",
        clear=True,
        before="assert a",
        after="assert True",
        before_line=2,
        after_line=2,
        fact="Weakened check.",
    )
    look_later_calls: list[str] = []
    monkeypatch.setattr(keeper._engine, "ask", fake_ask)
    monkeypatch.setattr(keeper, "_look_later", look_later_calls.append)

    try:
        session = await db.create_session(title="TouchedRace", workspace_path=str(repo), model_id="m")
        await keeper.created(session)
        record = keeper.record_of(session.id)
        assert record is not None
        record.start = start
        record.is_copy = False
        record.touched = ["test_a.py"]

        async def fake_guard(*args: Any, **kwargs: Any) -> list[GuardFinding]:
            return [finding]

        async def fake_rf(*args: Any, **kwargs: Any) -> ReadFirst:
            record.touched.append("b.py")
            return ReadFirst(base=start, tree=head_tree, total=99)

        monkeypatch.setattr(keeper.checker, "compute_guard", fake_guard)
        monkeypatch.setattr(keeper, "compute_read_first", fake_rf)

        returned = await keeper.look(session.id, run_guard=True)
        assert returned is not None and returned.tree == head_tree
        assert record.facts is not None and record.facts.tree == head_tree
        assert record.guard_tree == head_tree
        assert [item.id for item in record.guard_findings] == ["g1"]
        assert record.read_first is None
        assert look_later_calls == [session.id]
        saved = json.loads((await db.load_work())[session.id])
        assert saved["guard_tree"] == head_tree
        assert [item["id"] for item in saved["guard_findings"]] == ["g1"]
    finally:
        await keeper.close()
