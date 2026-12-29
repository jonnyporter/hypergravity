"""Real Git copies on invented projects. No live agents or accounts."""
import asyncio
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from hypergravity_server import git_run, git_work
from hypergravity_server.agents import team_copies as copies

_SOURCE = "def first():\n    return 1\n\ndef second():\n    return 2\n"


@pytest.fixture
async def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    root = tmp_path / "project"
    root.mkdir()
    await git_run.do(root, "init", "-b", "work")
    (root / "shared.py").write_text(_SOURCE)
    (root / "other.txt").write_text("before\n")
    await git_run.do(root, "add", ".")
    await git_run.do(root, "-c", "user.name=Trial", "-c", "user.email=test@example.invalid", "commit", "-m", "base")
    return str(root), await copies.clean_base(str(root))


async def writer(project: tuple[str, str], **files: str) -> copies.Delta:
    root, base = project
    folder = await git_work.make_copy(root, uuid.uuid4().hex, base)
    for name, content in files.items():
        Path(folder, name).write_text(content)
    return await copies.changes(folder, base, str)


async def test_two_writers_then_a_tester_see_the_same_combination(project: tuple[str, str]) -> None:
    root, base = project
    first = await writer(project, **{"shared.py": _SOURCE.replace("return 1", "x = 10\n    return x"),
                                    "extra.txt": "extra"})
    second = await writer(project, **{"shared.py": _SOURCE.replace("return 2", "return 20")})
    both = await copies.plan(root, base, [first, second])
    assert not both.issue and not both.conflicts
    assert both.files == ["extra.txt", "shared.py"]
    assert (await copies.plan(root, base, [second, first])).patch == both.patch
    tester = await copies.prepare(root, uuid.uuid4().hex, base, both.patch)
    result = _SOURCE.replace("return 1", "x = 10\n    return x").replace("return 2", "return 20")
    assert Path(tester, "shared.py").read_text() == result
    assert Path(tester, "extra.txt").read_text() == "extra"
    Path(tester, "check.py").write_text("assert first() == 10\n")
    tests = await copies.changes(tester, base, str, both.patch)
    assert tests.files == ["check.py"] and "shared.py" not in tests.patch
    final = await copies.plan(root, base, [first, second, tests])
    assert final.files == ["check.py", "extra.txt", "shared.py"]
    db = SimpleNamespace(create_session=AsyncMock(return_value=SimpleNamespace(id="review")))
    session = SimpleNamespace(agent_id="trial", model_id="", sandbox_policy="read-only")
    assert await copies.combine(root, base, [final], db, session) == "review"
    details = db.create_session.await_args.kwargs
    assert details["agent_mode"] == "ask" and details["copy_of"] == root
    review = Path(details["workspace_path"])
    assert (review / "shared.py").read_text() == result
    assert (review / "check.py").read_text() == "assert first() == 10\n"
    assert await git_run.do(review, "diff", "--cached") == ""
    assert Path(root, "shared.py").read_text() == _SOURCE
    assert await copies.clean_base(root) == base


async def test_dependent_cannot_remove_an_earlier_change(project: tuple[str, str]) -> None:
    root, base = project
    first = await writer(project, **{"shared.py": _SOURCE.replace("return 1", "return 10")})
    folder = await git_work.make_copy(root, uuid.uuid4().hex, base)
    await copies.apply(folder, first.patch)
    shared = Path(folder, "shared.py")
    shared.write_text(shared.read_text().replace("return 2", "return 20"))
    next_edit = await copies.changes(folder, base, str, first.patch)
    assert "-    return 1\n" not in next_edit.patch
    both = await copies.plan(root, base, [first, next_edit])
    assert not both.issue and "return 10" in both.patch and "return 20" in both.patch
    shared.write_text(_SOURCE)
    undo = await copies.changes(folder, base, str, first.patch)
    blocked = await copies.plan(root, base, [first, undo])
    assert blocked.issue and blocked.conflicts == ["shared.py"] and not blocked.patch


async def test_only_clashing_paths_are_reported_and_no_partial_patch(project: tuple[str, str]) -> None:
    root, base = project
    a = await writer(project, **{"shared.py": _SOURCE.replace("1", "10"), "other.txt": "one\n", "new.md": "a"})
    b = await writer(project, **{"shared.py": _SOURCE.replace("2", "20"), "other.txt": "two\n", "new.md": "b"})
    blocked = await copies.plan(root, base, [a, b])
    assert blocked.issue and blocked.conflicts == ["new.md", "other.txt"] and not blocked.patch
    assert await copies.clean_base(root) == base


@pytest.mark.parametrize("kind", ["hidden", "skipped", "busy"])
async def test_even_a_clean_looking_project_may_be_unsafe(project: tuple[str, str], kind: str) -> None:
    root, _ = project
    if kind == "hidden":
        await git_run.do(root, "config", "status.showUntrackedFiles", "no")
        Path(root, "private.txt").write_text("personal")
    elif kind == "skipped":
        await git_run.do(root, "update-index", "--skip-worktree", "other.txt")
        Path(root, "other.txt").write_text("personal")
    else:
        Path(root, ".git", "index.lock").touch()
    assert not await git_run.do(root, "status", "--porcelain")
    with pytest.raises(git_run.GitProblem):
        await copies.clean_base(root)


@pytest.mark.parametrize(("name", "content"), [
    ("credentials.json", "personal"), ("dev.env", "personal"), ("private.pem", "personal"),
    ("other.txt", "-----BEGIN PRIVATE KEY-----\nexample only\n"), ("log.txt", "API_KEY='sk-test-4829123abc'"),
])
async def test_sensitive_content_stays_in_the_individual_copy(
    project: tuple[str, str], name: str, content: str,
) -> None:
    delta = await writer(project, **{name: content})
    assert delta.issue and not delta.patch


async def test_failed_or_cancelled_creation_leaves_no_stray_copy(project: tuple[str, str]) -> None:
    root, base = project
    patch = (await writer(project, **{"shared.py": _SOURCE.replace("1", "10"), "new.txt": "new"})).patch
    before = await git_run.do(root, "worktree", "list", "--porcelain")
    branches = await git_run.do(root, "branch", "--list")
    with pytest.raises(git_run.GitProblem):
        await copies.prepare(root, uuid.uuid4().hex, base, "invalid")
    assert await git_run.do(root, "worktree", "list", "--porcelain") == before
    db = SimpleNamespace(create_session=AsyncMock(side_effect=asyncio.CancelledError),
                         get_session=AsyncMock(return_value=None))
    session = SimpleNamespace(agent_id="trial", model_id="", sandbox_policy="read-only")
    with pytest.raises(asyncio.CancelledError):
        await copies.combine(root, base, [copies.Delta(["shared.py", "new.txt"], patch)], db, session)
    assert await git_run.do(root, "worktree", "list", "--porcelain") == before
    assert await git_run.do(root, "branch", "--list") == branches
    assert await copies.clean_base(root) == base


async def test_deleted_files_count_and_cannot_overwrite_another_writer(project: tuple[str, str]) -> None:
    root, base = project
    folder = await git_work.make_copy(root, uuid.uuid4().hex, base)
    Path(folder, "other.txt").unlink()
    deletion = await copies.changes(folder, base, str)
    assert deletion.files == ["other.txt"] and "deleted file mode" in deletion.patch
    peer = await writer(project, **{"other.txt": "edit\n"})
    clash = await copies.plan(root, base, [deletion, peer])
    assert clash.conflicts == ["other.txt"] and clash.issue and not clash.patch
    tester = await copies.prepare(root, uuid.uuid4().hex, base, deletion.patch)
    assert not Path(tester, "other.txt").exists()
    assert not (await copies.changes(tester, base, str, deletion.patch)).files
    assert Path(root, "other.txt").read_text() == "before\n"


@pytest.mark.parametrize(("left", "right"), [("Readme.md", "README.md"), ("docs", "docs/readme.md"),
                                            ("caf\u00e9", "cafe\u0301")])
async def test_aliases_and_parent_paths_clash_before_a_copy_is_created(
    project: tuple[str, str], left: str, right: str,
) -> None:
    root, base = project
    result = await copies.plan(root, base, [copies.Delta([left], "first"), copies.Delta([right], "second")])
    assert result.conflicts == sorted([left, right]) and result.issue and not result.patch


async def test_copy_location_collision_leaves_existing_files_and_branches_alone(project: tuple[str, str]) -> None:
    root, base = project
    identifier = uuid.uuid4().hex
    target = git_work.copies_folder() / f"project-{identifier[:6]}"
    target.mkdir(parents=True)
    (target / "personal.txt").write_text("personal")
    with pytest.raises(git_run.GitProblem):
        await copies.prepare(root, identifier, base, "")
    assert await git_run.do(root, "branch", "--list") == "* work"
    assert (target / "personal.txt").read_text() == "personal"


async def test_rollback_keeps_later_edits_and_ignores_unowned_copies(project: tuple[str, str]) -> None:
    root, base = project
    patch = (await writer(project, **{"other.txt": "handoff\n"})).patch
    identifier = uuid.uuid4().hex
    folder = await copies.prepare(root, identifier, base, patch)
    await copies.discard(folder, uuid.uuid4().hex, base, patch)
    assert Path(folder, "other.txt").read_text() == "handoff\n"
    Path(folder, "personal.txt").write_text("later")
    await copies.discard(folder, identifier, base, patch)
    assert Path(folder, "other.txt").read_text() == "handoff\n"
    assert Path(folder, "personal.txt").read_text() == "later"
    assert await copies.clean_base(root) == base


@pytest.mark.parametrize(("first", "second", "expected"), [
    ("line one\n" + _SOURCE, _SOURCE.rstrip() + "0", "line one\n" + _SOURCE.rstrip() + "0"),
    (_SOURCE.replace("    return 1\n", ""), _SOURCE + "last\n",
     _SOURCE.replace("    return 1\n", "") + "last\n"),
    (_SOURCE.replace("return 1", "return 10"), _SOURCE.replace("return 1", "return 11"), None),
    ("new line\n" + _SOURCE, "something else\n" + _SOURCE, None),
    (_SOURCE.replace("return 1", "return 10"), _SOURCE.replace("return 1", "return 10"), None),
])
async def test_exact_positions_and_strict_clashes(
    project: tuple[str, str], first: str, second: str, expected: str | None,
) -> None:
    root, base = project
    left = await writer(project, **{"shared.py": first})
    right = await writer(project, **{"shared.py": second})
    result = await copies.plan(root, base, [left, right])
    if expected is None:
        assert result.conflicts == ["shared.py"] and result.issue and not result.patch
    else:
        assert not result.conflicts and not result.issue
        folder = await copies.prepare(root, uuid.uuid4().hex, base, result.patch)
        assert Path(folder, "shared.py").read_text() == expected


async def test_scratch_index_and_objects_stay_private(project: tuple[str, str]) -> None:
    root, base = project
    original = Path(root, ".git", "index").read_bytes()
    objects = set(Path(root, ".git", "objects").rglob("*"))
    left = await writer(project, **{"shared.py": _SOURCE.replace("1", "10")})
    right = await writer(project, **{"shared.py": _SOURCE.replace("2", "20")})
    assert (await copies.plan(root, base, [left, right])).patch
    assert Path(root, ".git", "index").read_bytes() == original
    assert set(Path(root, ".git", "objects").rglob("*")) == objects


async def test_cancellation_during_creation_removes_the_unclaimed_copy(
    project: tuple[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, base = project
    before = await git_run.do(root, "worktree", "list", "--porcelain")
    made = asyncio.Event()
    release = asyncio.Event()
    create = git_work.make_copy

    async def delay(*args: str) -> str:
        path = await create(*args)
        made.set()
        await release.wait()
        return path

    monkeypatch.setattr(git_work, "make_copy", delay)
    task = asyncio.create_task(copies.prepare(root, uuid.uuid4().hex, base, ""))
    await asyncio.wait_for(made.wait(), timeout=8)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await git_run.do(root, "worktree", "list", "--porcelain") == before
    assert await git_run.do(root, "branch", "--list") == "* work"


async def test_review_session_that_was_already_saved_keeps_its_copy(project: tuple[str, str]) -> None:
    root, base = project
    delta = await writer(project, **{"other.txt": "review\n"})
    db = SimpleNamespace(create_session=AsyncMock(side_effect=asyncio.CancelledError),
                         get_session=AsyncMock(return_value=SimpleNamespace(id="saved")))
    session = SimpleNamespace(agent_id="trial", model_id="", sandbox_policy="read-only")
    with pytest.raises(asyncio.CancelledError):
        await copies.combine(root, base, [delta], db, session)
    folder = db.create_session.await_args.kwargs["workspace_path"]
    assert Path(folder, "other.txt").read_text() == "review\n"
    assert await copies.clean_base(root) == base


async def test_a_late_original_edit_stops_combination(project: tuple[str, str]) -> None:
    root, base = project
    delta = await writer(project, **{"other.txt": "review\n"})
    before = await git_run.do(root, "worktree", "list", "--porcelain")
    Path(root, "other.txt").write_text("mine\n")
    with pytest.raises(git_run.GitProblem):
        await copies.prepare(root, uuid.uuid4().hex, base, delta.patch)
    assert Path(root, "other.txt").read_text() == "mine\n"
    assert await git_run.do(root, "worktree", "list", "--porcelain") == before


@pytest.mark.parametrize("kind", ["link", "binary", "masked", "large"])
async def test_unsafe_inputs_block_the_whole_handoff(project: tuple[str, str], kind: str) -> None:
    root, base = project
    folder = await git_work.make_copy(root, uuid.uuid4().hex, base)
    Path(folder, "safe.txt").write_text("plain text")
    item = Path(folder, "new.txt")
    if kind == "link":
        item.symlink_to(Path(root, "other.txt"))
    elif kind == "large":
        item.write_bytes(b"x" * 1_500_001)
    elif kind == "binary":
        item.write_bytes(b"\0\x01")
    else:
        item.write_text("fixture words")
    delta = await copies.changes(folder, base, lambda text: text.replace("fixture words", "(hidden)"))
    assert delta.issue and not delta.patch
    safe = await writer(project, **{"tests.txt": "safe"})
    result = await copies.plan(root, base, [safe, delta])
    assert result.issue and not result.patch
