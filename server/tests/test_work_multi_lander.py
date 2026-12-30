"""Real branches, copies and a separate helper that dies without running its cleanup."""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from office import Desk, Office, desk, git, make_repo, office, own_surroundings, put  # noqa: F401

from hypergravity_server import git_merge, git_multi
from hypergravity_server.agent import AgentRunner, ApprovalManager, SessionBroadcaster
from hypergravity_server.db import Database
from hypergravity_server.engine import Engine
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import SessionSummary
from hypergravity_server.projects import Projects
from hypergravity_server.work import RepoRecord, WorkRecord
from hypergravity_server.work_keeper import WorkKeeper
from hypergravity_server.work_multi_lander import Expected, Journal, WorkMultiLander


async def group(keeper: WorkKeeper, root: Path, *, line: int = 4) -> tuple[SessionSummary, list[RepoRecord]]:
    repos = []
    sid = uuid.uuid4().hex
    for name in ("api", "app", "web"):
        path = root / name
        if not path.exists():
            make_repo(path)
        repos.append(RepoRecord(id=name, path=str(path), name=name, target="main", rel_path=name,
                                start=git(path, "rev-parse", "main")))
    copies = await git_multi.make_multi_copy(str(root), sid, repos)
    for r in repos:
        r.folder = copies.folders[r.id]
        if r.id != "web":
            put(Path(r.folder), line, f"Edit {line} in {r.name}")
    made = await keeper._db.create_session(
        session_id=sid, title="Billing", workspace_path=copies.copy_root, copy_of=str(root), agent_id="claude",
        agent_mode="agent", model_id="default",
    )
    record = WorkRecord(folder=copies.copy_root, is_copy=True, project=str(root), repos=repos)
    keeper._records[sid] = record
    await keeper.save(sid)
    return made, repos


async def expected(keeper: WorkKeeper, repos: list[RepoRecord]) -> dict[str, Expected]:
    result = {}
    for r in repos:
        facts = await keeper.repo_facts(r)
        assert facts.tip and facts.tree
        result[r.id] = Expected(tip=facts.tip, tree=facts.tree, target_tip=facts.target_tip)
    return result


async def merge(keeper: WorkKeeper, session: SessionSummary, repos: list[RepoRecord]) -> Journal:
    await keeper.multi.start(session, await expected(keeper, repos), {})
    await keeper.multi.tasks[session.id]
    return keeper.multi.latest[session.id]


def targets(repos: list[RepoRecord]) -> dict[str, str]:
    return {r.id: git(Path(r.path), "rev-parse", "main") for r in repos}


def _executable(folder: str, sign: str) -> None:
    if sys.platform == "win32":  # Files have no such right there, and Git only keeps it in its index.
        git(Path(folder), "update-index", f"--chmod={sign}", "a.txt")
    else:
        Path(folder, "a.txt").chmod(0o755 if sign == "+x" else 0o644)


async def test_rollback_checks_disk_index_and_tip_before_any_write(office: Office, tmp_path: Path) -> None:
    keeper = office.keeper
    session, repos = await group(keeper, tmp_path / "pool")
    api, app, _ = repos
    repos = [api, app]
    before = targets(repos)
    j = Journal(session_id=session.id, project=str(tmp_path / "pool"), repos=["api", "app"])
    for r in repos:
        git(Path(r.folder), "commit", "-qam", "Make edits")
        j.targets[r.id] = "main"
        j.before_target_tips[r.id] = before[r.id]
        tip = git(Path(r.folder), "rev-parse", "HEAD")
        after = await git_merge.join(r.path, before[r.id], tip, "Merge edits")
        j.manifests[r.id] = await git_multi.build_manifest(r.path, before[r.id], after)
        j.prepared_merges[r.id] = after
    await keeper.multi.save(j, "applying")
    for r in repos:
        await keeper.multi.apply(r, j, {})
    await keeper.multi.save(j, "landed")
    merged = targets(repos)
    assert merged == j.prepared_merges
    text = Path(app.path, "a.txt")
    original = text.read_bytes()
    text.write_text("mine")
    with pytest.raises(GitProblem):
        await keeper.multi.undo(session, j.landing_id, merged, False)
    assert targets(repos) == merged and text.read_text() == "mine"
    text.write_bytes(original)
    _executable(app.path, "+x")
    with pytest.raises(GitProblem):
        await keeper.multi.undo(session, j.landing_id, merged, False)
    _executable(app.path, "-x")
    unrelated = Path(api.path, "b.txt")
    unrelated.write_text("my staged work")
    git(Path(api.path), "add", "b.txt")
    await keeper.multi.undo(session, j.landing_id, merged, False)
    assert targets(repos) == before and git(Path(api.path), "show", ":b.txt") == "my staged work"


async def test_all_checked_or_none_and_a_person_moves_main(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keeper = office.keeper
    session, repos = await group(keeper, tmp_path / "pool")
    api, app, web = repos
    before = targets(repos)
    original = keeper.multi.apply
    run_checks = keeper.lander._run_branch_checks
    checked = []

    async def check(sha: str, project: str, policy: str) -> None:
        checked.append(project)
        assert "Edit 4" in git(Path(project), "show", f"{sha}:a.txt")
        if project == app.path:
            raise GitProblem("Failed")

    monkeypatch.setattr(keeper.lander, "_run_branch_checks", check)
    j = await merge(keeper, session, repos)
    assert j.phase == "aborted" and j.failed_check_repos == ["app"]
    assert targets(repos) == before and checked == [api.path, app.path]
    monkeypatch.setattr(keeper.lander, "_run_branch_checks", run_checks)

    async def fail(r: RepoRecord, j: Journal, hooks: dict[str, str]) -> None:
        if r.id == "app":
            raise GitProblem("No room left")
        await original(r, j, hooks)

    monkeypatch.setattr(keeper.multi, "apply", fail)
    j = await merge(keeper, session, repos)
    assert j.phase == "rolled_back" and targets(repos) == before

    async def move(r: RepoRecord, j: Journal, hooks: dict[str, str]) -> None:
        if r.id == "app":
            put(Path(api.path), 7, "Mine")
            git(Path(api.path), "commit", "-qam", "My change")
            raise GitProblem("No room left")
        await original(r, j, hooks)

    monkeypatch.setattr(keeper.multi, "apply", move)
    j = await merge(keeper, session, repos)
    assert j.phase == "partial" and j.states == {"api": "moved", "app": "not_merged"}
    with pytest.raises(GitProblem):
        await keeper.multi.undo(session, j.landing_id, j.prepared_merges, True)
    assert "Mine" in Path(api.path, "a.txt").read_text()
    assert targets(repos)["web"] == before["web"]


async def test_same_pair_at_once_and_undo_refuses_a_later_commit(office: Office, tmp_path: Path) -> None:
    k = office.keeper
    one, a = await group(k, tmp_path / "pool")
    two, b = await group(k, tmp_path / "pool", line=14)
    async with k.lander._turn_lock(a[0].path):
        await k.multi.start(one, await expected(k, a), {})
        await k.multi.start(two, await expected(k, b), {})
        assert k.lander.is_busy(a[0].path)
        tasks = list(k.multi.tasks.values())
    await asyncio.gather(*tasks)
    j = k.multi.latest[one.id]
    assert j.phase == "landed" and k.multi.latest[two.id].phase == "aborted"
    assert all(r.is_in_main for r in a[:2])
    put(Path(a[1].path), 17, "Mine")
    git(Path(a[1].path), "commit", "-qam", "Another change")
    after = targets(a)
    with pytest.raises(GitProblem):
        await k.multi.undo(one, j.landing_id, j.prepared_merges, False)
    assert targets(a) == after


_KILL = 9  # On Windows any number ends a program at once, and is what it ends with.


async def die_at(db_file: str, sid: str, stop: str) -> None:
    db = Database(db_file)
    await db.init()
    runner = AgentRunner(db=db, lmstudio=LMStudioClient(base_url="http://127.0.0.1:9"),
                         broadcaster=SessionBroadcaster(), approvals=ApprovalManager())
    k = WorkKeeper(runner, Engine(), Projects(db))
    await k.start()
    save = k.multi.save
    apply = k.multi.apply

    def hit(name: str) -> None:
        if stop == name:
            os.kill(os.getpid(), _KILL)

    async def saving(j: Journal, phase: Any) -> None:
        await save(j, phase)
        hit(f"{phase}-{len(j.applied_repos)}")

    async def moving(r: RepoRecord, j: Journal, hooks: dict[str, str]) -> None:
        if stop == "half-written":
            Path(r.path, "a.txt").write_text("incomplete")
            hit(stop)
        await apply(r, j, hooks)
        hit(r.id)

    k.multi.save = saving
    k.multi.apply = moving
    session = await db.get_session(sid)
    record = k.record_of(sid)
    assert session and record
    await merge(k, session, record.repos)
    raise AssertionError(stop)


@pytest.mark.parametrize(("stop", "phase"), [
    ("preparing-0", "aborted"), ("prepared-0", "aborted"), ("applying-0", "aborted"),
    ("half-written", "partial"), ("api", "partial"), ("applying-1", "partial"),
    ("app", "landed"), ("applying-2", "landed"), ("proving-2", "landed"), ("landed-2", "landed"),
])
async def test_killed_helper_never_replays_a_write(office: Office, tmp_path: Path, stop: str, phase: str) -> None:
    k = office.keeper
    session, repos = await group(k, tmp_path / "pool")
    before = targets(repos)
    helper = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "import asyncio, sys; sys.path.insert(0, sys.argv[1]); "
        "from test_work_multi_lander import die_at; asyncio.run(die_at(*sys.argv[2:]))",
        str(Path(__file__).parent), str(k._db.db_path), session.id, stop,
    )
    try:
        assert await helper.wait() == (-_KILL if sys.platform != "win32" else _KILL)
    finally:
        if helper.returncode is None:
            helper.kill()
            await helper.wait()
    stopped = targets(repos)
    await k.start()
    j = k.multi.latest[session.id]
    assert j.phase == phase and targets(repos) == stopped
    assert not k.records[session.id].landing_pending
    if phase == "aborted":
        assert stopped == before
    elif phase == "landed":
        assert all(r.is_in_main for r in k.records[session.id].repos[:2])
    elif stop == "half-written":
        assert j.states["api"] == "dirty" and Path(repos[0].path, "a.txt").read_text() == "incomplete"
    else:
        assert j.states == {"api": "merged", "app": "not_merged"}
        await k.multi.undo(session, j.landing_id, {"api": stopped["api"]}, True)
        assert targets(repos) == before


async def test_second_clash_cannot_land_the_first(office: Office, tmp_path: Path) -> None:
    k = office.keeper
    session, repos = await group(k, tmp_path / "both")
    api, app, _ = repos
    put(Path(app.path), 4, "Changed while working")
    git(Path(app.path), "commit", "-qam", "Change in main")
    before = targets(repos)
    j = await merge(k, session, repos)
    assert j.phase == "aborted" and j.clash_repos == ["app"]
    assert targets(repos) == before and git(Path(api.folder), "log", "-1", "--format=%s") == "Billing"
    assert k.work_for(session).why == "clash"


async def test_detached_submodule_is_linked_to_its_prepared_merge_and_undo(office: Office, tmp_path: Path) -> None:
    k = office.keeper
    root = make_repo(tmp_path / "super")
    remote = make_repo(tmp_path / "upstream")
    inner = root / "libs/core"
    git(root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-b", "main", str(remote), "libs/core")
    git(root, "commit", "-qm", "Add library")
    git(inner, "checkout", "-q", "--detach")
    repos = [
        RepoRecord(id="super", path=str(root), name="Super", rel_path=".", target="main"),
        RepoRecord(id="core", path=str(inner), name="Core", rel_path="libs/core", target="main",
                   kind="submodule", parent_repo_id="super"),
    ]
    before = targets(repos)
    sid = uuid.uuid4().hex
    copies = await git_multi.make_multi_copy(str(root), sid, repos)
    for r in repos:
        r.folder = copies.folders[r.id]
        r.start = before[r.id]
    put(Path(repos[1].folder), 5, "New library")
    session = await k._db.create_session(session_id=sid, title="Update library", workspace_path=copies.copy_root,
                                         copy_of=str(root), agent_id="claude", agent_mode="agent", model_id="default")
    record = WorkRecord(folder=copies.copy_root, is_copy=True, project=str(root), repos=repos)
    k._records[sid] = record
    await k.save(sid)
    j = await merge(k, session, repos)
    assert j.phase == "landed", j.model_dump()
    assert set(j.applied_repos) == {"super", "core"}
    assert git(root, "rev-parse", "HEAD:libs/core") == j.prepared_merges["core"] == git(inner, "rev-parse", "HEAD")
    assert not git(root, "status", "--porcelain")
    await k.multi.undo(session, j.landing_id, targets(repos), False)
    assert targets(repos) == before
    assert git(inner, "rev-parse", "HEAD") == before["core"] and not git(root, "status", "--porcelain")


async def test_cancel_before_the_task_runs_leaves_a_retryable_session(office: Office, tmp_path: Path) -> None:
    k = office.keeper
    session, repos = await group(k, tmp_path / "cancel")
    before = targets(repos)
    async with k.lander._turn_lock(repos[0].path):
        await k.multi.start(session, await expected(k, repos), {})
        task = k.multi.tasks[session.id]
        k.multi.cancel(session.id)
        await asyncio.wait_for(task, 15)
    assert k.multi.latest[session.id].phase == "aborted"
    assert not k.records[session.id].landing_pending and targets(repos) == before
    assert (await merge(k, session, repos)).phase == "landed"


async def test_changes_during_the_final_check_are_not_committed_or_merged(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = office.keeper
    session, repos = await group(k, tmp_path / "changed")
    before = targets(repos)

    async def edit(sha: str, project: str, policy: str) -> None:
        if project == repos[1].path:
            put(Path(repos[0].folder), 13, "My new edit")

    monkeypatch.setattr(k.lander, "_run_branch_checks", edit)
    assert (await merge(k, session, repos)).phase == "aborted"
    assert targets(repos) == before
    assert "My new edit" in git(Path(repos[0].folder), "diff")


async def test_secret_in_a_message_stops_before_the_first_commit(office: Office, tmp_path: Path) -> None:
    k = office.keeper
    session, repos = await group(k, tmp_path / "private")
    start = await expected(k, repos)
    secret = "blueberry_harvest_7735"
    Path(repos[1].path, ".env").write_text(f"API_KEY={secret}\n")
    with pytest.raises(GitProblem) as rejected:
        await k.multi.start(session, start, {repos[0].id: secret})
    assert secret not in str(rejected.value)
    assert not k.multi.tasks and not await k._db.load_multi_landings()
    assert all(git(Path(r.folder), "rev-parse", "HEAD") == r.start for r in repos)


async def test_switching_branches_during_apply_cannot_advance_the_other_branch(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, repos = await group(office.keeper, tmp_path / "pool")
    api, app, _ = repos
    before = targets(repos)
    move = git_merge._move_to

    async def switched(folder: str, tip: str, **kwargs: Any) -> None:
        if folder == app.path:
            git(Path(folder), "switch", "-qc", "elsewhere")
        await move(folder, tip, **kwargs)

    monkeypatch.setattr(git_merge, "_move_to", switched)
    j = await merge(office.keeper, session, repos)
    assert j.phase == "rolled_back" and j.reverted_repos == [api.id]
    assert targets(repos) == before
    assert git(Path(app.path), "rev-parse", "elsewhere") == before[app.id]


async def test_cleanup_waits_for_all_repositories_then_recreates_the_layout(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import AsyncMock

    from hypergravity_server.engine import EngineProblem
    from hypergravity_server.projects import ProjectRepo

    k = office.keeper
    root = tmp_path / "pool"
    session, repos = await group(k, root)
    project_repos = [ProjectRepo.model_validate(r.model_dump()) for r in repos]
    await k._chosen.change(str(root), repos=project_repos)
    folder = Path(session.workspace_path)
    with pytest.raises(GitProblem):
        await k.lander.clean_up(session)
    j = await merge(k, session, repos)
    assert j.phase == "landed"
    monkeypatch.setattr(k.projects, "running_strict", AsyncMock(side_effect=EngineProblem("Timeout")))
    with pytest.raises(GitProblem):
        await k.lander.clean_up(session)
    monkeypatch.setattr(k.projects, "running_strict", AsyncMock(return_value=[]))
    stray = folder / "web" / "mine"
    stray.write_text("Please keep")
    with pytest.raises(GitProblem):
        await k.lander.clean_up(session)
    assert stray.read_text() == "Please keep"
    stray.unlink()
    await k.lander.clean_up(session)
    assert not folder.exists()
    original = await k._db.get_session(session.id)
    assert original and original.workspace_path == str(root)
    reopened = await k.lander.made_ready(original)
    assert reopened.is_in_copy and reopened.workspace_path != str(root)
    assert all(Path(reopened.workspace_path, r.name, "a.txt").exists() for r in repos)
    assert not k.records[session.id].landing_id and session.id not in k.multi.latest


async def test_retry_keeps_the_first_merge_in_the_same_undo(
    office: Office, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = office.keeper
    session, repos = await group(k, tmp_path / "both")
    before = targets(repos)
    apply = k.multi.apply

    async def stop(r: RepoRecord, j: Journal, hooks: dict[str, str]) -> None:
        if r.id == "app":
            raise GitProblem("Busy")
        await apply(r, j, hooks)

    async def busy(*args: Any) -> None:
        raise GitProblem("Busy")

    with monkeypatch.context() as changes:
        changes.setattr(k.multi, "apply", stop)
        changes.setattr(git_multi, "revert_moved", busy)
        j = await merge(k, session, repos)
    assert j.phase == "partial" and j.applied_repos == ["api"]
    api = targets(repos)["api"]
    assert api != before["api"]
    with monkeypatch.context() as changes:
        changes.setattr(k.multi, "apply", stop)
        failed = await merge(k, session, repos)
    assert failed.phase == "partial" and targets(repos)["api"] == api
    retried = await merge(k, session, repos)
    assert retried.phase == "landed" and retried.prepared_merges["api"] == api
    await k.multi.undo(session, retried.landing_id, retried.prepared_merges, False)
    assert targets(repos) == before


async def test_a_push_outside_the_helper_stops_undo_before_either_write(office: Office, tmp_path: Path) -> None:
    k = office.keeper
    session, repos = await group(k, tmp_path / "both")
    j = await merge(k, session, repos)
    assert j.phase == "landed"
    merged = targets(repos)
    server = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", str(server))
    git(Path(repos[1].path), "remote", "add", "origin", str(server))
    git(Path(repos[1].path), "push", "-q", "origin", "main")
    with pytest.raises(GitProblem, match="app"):
        await k.multi.undo(session, j.landing_id, j.prepared_merges, False)
    assert targets(repos) == merged
