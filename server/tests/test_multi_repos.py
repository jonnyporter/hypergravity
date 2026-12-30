"""Tests for multi-repo schema, models, discovery, classification, and path guards."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from hypergravity_server.db import Database
from hypergravity_server.models import (
    CommitRequest,
    CreateSessionRequest,
    RepoCommit,
    Work,
    WorkChanges,
    WorkChecks,
    WorkClash,
    WorkLanding,
    WorkMain,
    WorkRepo,
)
from hypergravity_server.multi_repos import (
    RepoConfigError,
    RepoPathError,
    apply_repo_choices,
    classify_repo,
    discover_repos,
    is_multi_repo,
    parse_gitmodules,
    resolve_repo_path,
    select_session_repos,
)
from hypergravity_server.projects import Project, ProjectRepo, ProjectRepoChoice, Projects
from tests.support.rights import without


def _git(folder: Path, *args: str, env: dict[str, str] | None = None) -> str:
    merged = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@localhost",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@localhost",
        "GIT_CONFIG_NOSYSTEM": "1",
        **(env or {}),
    }
    return subprocess.run(
        ["git", *args],
        cwd=folder,
        env=merged,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _make_repo(folder: Path, *, branch: str = "main", remote: str | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "-q", "-b", branch)
    (folder / "README.md").write_text(f"{folder.name}\n")
    _git(folder, "add", "README.md")
    _git(folder, "commit", "-qm", "Initial")
    if remote is not None:
        _git(folder, "remote", "add", "origin", remote)
    return folder.resolve()


def _make_bare_repo(folder: Path, *, branch: str = "main") -> Path:
    work = folder.parent / f"{folder.name}-seed"
    _make_repo(work, branch=branch)
    _git(folder.parent, "clone", "--bare", "-q", str(work), str(folder))
    return folder.resolve()


# ------------------------------------------------------------------ database


async def test_multi_landings_table_roundtrip(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.init()

    state = {
        "before_target_tips": {"api": "a" * 40, "app": "b" * 40},
        "before_source_tips": {"api": "c" * 40, "app": "d" * 40},
        "prepared_merges": {"api": "e" * 40},
        "manifests": {"api": []},
        "applied_repos": ["api"],
        "push_results": {},
        "errors": {},
        "repos": ["api", "app"],
    }
    await db.save_multi_landing(
        "land-1", "sess-1", "/work/harbor", "applying", json.dumps(state), updated_at="2026-12-26T01:00:00Z"
    )
    await db.save_multi_landing(
        "land-2", "sess-2", "/work/other", "aborted", "{}", updated_at="2026-12-26T02:00:00Z"
    )

    loaded = await db.get_multi_landing("land-1")
    assert loaded is not None
    assert loaded["session_id"] == "sess-1"
    assert loaded["project"] == "/work/harbor"
    assert loaded["phase"] == "applying"
    assert json.loads(loaded["state_json"]) == state

    await db.save_multi_landing(
        "land-1", "sess-1", "/work/harbor", "partial", json.dumps({**state, "errors": {"app": "clash"}}),
        updated_at="2026-12-26T03:00:00Z",
    )
    updated = await db.get_multi_landing("land-1")
    assert updated is not None and updated["phase"] == "partial"

    assert [row["landing_id"] for row in await db.load_multi_landings()] == ["land-1", "land-2"]
    assert [row["landing_id"] for row in await db.load_multi_landings("/work/harbor")] == ["land-1"]
    assert [row["landing_id"] for row in await db.load_multi_landings(session_id="sess-2")] == ["land-2"]
    assert [row["landing_id"] for row in await db.load_multi_landings(phases=("partial",))] == ["land-1"]
    assert await db.load_multi_landings(phases=()) == []

    assert await db.delete_multi_landing("land-1") is True
    assert await db.delete_multi_landing("land-1") is False
    assert await db.get_multi_landing("land-1") is None


async def test_project_repos_persist_and_default_empty(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    await db.init()
    projects = Projects(db)
    await projects.start()

    assert projects.of("/work/single").repos == []
    await projects.change("/work/single", checks_by_itself=False)
    stored_single = await db.load_projects()
    assert "repos" not in json.loads(stored_single["/work/single"])

    repo_a = ProjectRepo(
        id="api", name="api", rel_path="api", path="/work/harbor/api",
        kind="git", target="main", remote="github.com/org/api",
    )
    repo_b = ProjectRepo(
        id="notes", name="notes", rel_path="notes", path="/work/harbor/notes",
        kind="plain", read_only=False,
    )
    saved = await projects.change("/work/harbor", repos=[repo_a, repo_b])
    assert saved.repos == [repo_a, repo_b]

    reloaded = Projects(db)
    await reloaded.start()
    assert reloaded.of("/work/harbor").repos == [repo_a, repo_b]


def test_project_repo_rejects_escaping_rel_path() -> None:
    also = (".git.", "api/.git ", "GIT~1/hooks") if sys.platform == "win32" else ()
    for bad in ("", "/abs/path", "../outside", "a/../../outside", "a\x00b", ".git", "api/.git", ".GIT", "api/.git\u200b", *also):
        with pytest.raises(ValidationError):
            ProjectRepo(id="x", name="x", rel_path=bad, path="/work/x")
    assert ProjectRepo(id="api", name="api", rel_path="api/", path="/work/api").rel_path == "api"
    assert ProjectRepo(id="root", name="root", rel_path="./", path="/work").rel_path == "."
    assert ProjectRepo(id="c", name="c", rel_path="caf\u0065\u0301", path="/work/cafe").rel_path == "caf\u00e9"


# ------------------------------------------------------------------ models


def test_create_session_request_repos_optional() -> None:
    assert CreateSessionRequest().repos is None
    assert CreateSessionRequest(repos=["api", "app"]).repos == ["api", "app"]
    assert CreateSessionRequest(repos=[]).repos == []


def test_commit_request_validator() -> None:
    assert CommitRequest(message="Fix retry").message == "Fix retry"
    assert CommitRequest(message="Fix retry", push=True).push is True
    multi = CommitRequest(
        repo_commits=[
            RepoCommit(repo_id="api", message="Rename field\n\nDetails"),
            RepoCommit(repo_id="app", message="Update client"),
        ]
    )
    assert multi.message is None
    assert multi.repo_commits is not None and len(multi.repo_commits) == 2
    assert multi.repo_commits[0].message == "Rename field\n\nDetails"

    for invalid in (
        {},
        {"message": ""},
        {"message": "   "},
        {"message": None, "repo_commits": []},
        {"message": "", "repo_commits": []},
        {"repo_commits": [{"repo_id": "api", "message": "   "}]},
        {"repo_commits": [{"repo_id": "  ", "message": "ok"}]},
        {
            "repo_commits": [
                {"repo_id": "api", "message": "first"},
                {"repo_id": "api", "message": "second"},
            ]
        },
    ):
        with pytest.raises(ValidationError):
            CommitRequest.model_validate(invalid)


def test_work_repos_single_or_empty_is_none_and_omitted() -> None:
    base = {"state": "ready", "why": "checked", "line": "3 passed"}
    repo_one = WorkRepo(
        id="api",
        name="api",
        rel_path="api",
        kind="git",
        remote="github.com/org/api",
        changes=WorkChanges(files=1, added=42, removed=5, commits=1),
        checks=WorkChecks(state="passed", passed=18),
        clash=WorkClash(state="none"),
        main=WorkMain(state="open", branch="main", lines=42),
    )
    repo_two = WorkRepo(id="app", name="app", rel_path="app", kind="git")

    for raw_repos in (None, [], [repo_one]):
        work = Work(**base, repos=raw_repos)
        assert work.repos is None
        dumped = work.model_dump()
        assert "repos" not in dumped
        assert "repos" not in json.loads(work.model_dump_json())

    multi = Work(**base, repos=[repo_one, repo_two])
    assert multi.repos is not None and len(multi.repos) == 2
    assert not is_multi_repo([repo_one])
    assert is_multi_repo(multi.repos)
    dumped_multi = multi.model_dump()
    assert [entry["id"] for entry in dumped_multi["repos"]] == ["api", "app"]
    assert dumped_multi["repos"][0]["clash"] == {"state": "none", "with": []}

    parsed_old = Work.model_validate(base)
    assert parsed_old.repos is None


def test_work_landing_step_extensions() -> None:
    assert WorkLanding.Step.PREPARE_MERGES == "prepare_merges"
    assert WorkLanding.Step.APPLY_LOCAL == "apply_local"
    assert "prepare_merges" in WorkLanding.Step
    assert "apply_local" in WorkLanding.Step
    assert WorkLanding(step=WorkLanding.Step.APPLY_LOCAL, line="Merging").step == "apply_local"
    # Unknown/older steps like "wait" remain valid strings.
    assert WorkLanding(step="wait", line="Waiting").step == "wait"


# ------------------------------------------------------------------ discovery & classification


async def test_discover_and_classify_wrapper_repos(tmp_path: Path) -> None:
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    _make_repo(wrapper / "api", remote="https://user:secret@github.com/org/api.git")
    _make_repo(wrapper / "app")
    _make_repo(wrapper / "apps" / "web", remote="git@github.com:org/web.git")
    _make_repo(wrapper / "marketing" / "web")
    vendor = _make_repo(wrapper / "vendor")
    (wrapper / "notes").mkdir()
    (wrapper / "notes" / "todo.txt").write_text("plain folder\n")
    (wrapper / "node_modules" / "ignored_repo").mkdir(parents=True)
    _make_repo(wrapper / "node_modules" / "ignored_repo")

    outside = _make_repo(tmp_path / "outside")
    (wrapper / "escape_link").symlink_to(outside)

    # Make vendor/.git unwritable to represent a foreign or read-only repo.
    git_dir = vendor / ".git"
    if sys.platform == "win32":
        with without(git_dir, "(W)"):
            discovered = await discover_repos(str(wrapper))
    else:
        os.chmod(git_dir, 0o555)
        try:
            discovered = await discover_repos(str(wrapper))
        finally:
            os.chmod(git_dir, 0o755)

    by_rel = {repo.rel_path: repo for repo in discovered}
    assert set(by_rel) == {"api", "app", "apps/web", "marketing/web", "vendor"}
    assert "escape_link" not in by_rel
    assert "node_modules/ignored_repo" not in by_rel

    assert by_rel["api"].kind == "git"
    assert by_rel["api"].target == "main"
    assert by_rel["api"].remote == "github.com/org/api"
    assert by_rel["api"].read_only is False

    assert by_rel["app"].remote is None
    assert by_rel["app"].read_only is False

    # Duplicate basenames disambiguate with parent folders.
    assert by_rel["apps/web"].name == "apps/web"
    assert by_rel["marketing/web"].name == "marketing/web"
    assert by_rel["apps/web"].remote == "github.com/org/web"

    assert by_rel["vendor"].read_only is True

    plain = await classify_repo(str(wrapper), "notes")
    assert plain.kind == "plain"
    assert plain.target is None
    assert plain.remote is None
    assert plain.read_only is False


async def test_discover_and_opt_in_submodules(tmp_path: Path) -> None:
    sub_remote = _make_bare_repo(tmp_path / "core.git", branch="main")
    super_repo = _make_repo(tmp_path / "super", branch="main")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-b", "main", str(sub_remote), "libs/core")
    _git(super_repo, "commit", "-qm", "Add core submodule")

    # Add a second submodule without a branch in .gitmodules (detached HEAD).
    det_remote = _make_bare_repo(tmp_path / "det.git", branch="main")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(det_remote), "libs/det")
    _git(super_repo, "commit", "-qm", "Add detached submodule")
    _git(super_repo / "libs" / "det", "checkout", "-q", "--detach", "HEAD")

    # Plain untracked nested repo must not be auto-discovered inside a superproject.
    _make_repo(super_repo / "untracked_nested")

    discovered = await discover_repos(str(super_repo))
    by_rel = {repo.rel_path: repo for repo in discovered}
    assert list(by_rel) == [".", "libs/core", "libs/det"]
    assert by_rel["."].kind == "git"
    assert by_rel["libs/core"].kind == "submodule"
    assert by_rel["libs/core"].parent_repo_id == by_rel["."].id
    assert by_rel["libs/core"].target == "main"
    assert by_rel["libs/det"].kind == "submodule"
    assert by_rel["libs/det"].target is None

    # Opting in a detached submodule without a branch is refused.
    with pytest.raises(RepoConfigError, match="branch"):
        await apply_repo_choices(
            str(super_repo),
            [
                ProjectRepoChoice(rel_path=".", included=True),
                ProjectRepoChoice(rel_path="libs/det", included=True),
            ],
        )

    # Supplying an explicit branch or marking read_only succeeds.
    chosen = await apply_repo_choices(
        str(super_repo),
        [
            ProjectRepoChoice(rel_path=".", included=True),
            ProjectRepoChoice(rel_path="libs/core", included=True),
            ProjectRepoChoice(rel_path="libs/det", included=True, target="main"),
        ],
    )
    assert [repo.rel_path for repo in chosen] == [".", "libs/core", "libs/det"]
    assert chosen[2].target == "main"

    ro_chosen = await apply_repo_choices(
        str(super_repo),
        [
            ProjectRepoChoice(rel_path=".", included=True),
            ProjectRepoChoice(rel_path="libs/det", included=True, read_only=True),
        ],
    )
    assert ro_chosen[1].read_only is True

    # Writable submodule opted in without its parent is refused.
    with pytest.raises(RepoConfigError, match="parent"):
        await apply_repo_choices(
            str(super_repo),
            [ProjectRepoChoice(rel_path="libs/core", included=True, target="main")],
        )

    # Read-only submodule opted in without its parent clears parent_repo_id.
    ro_orphan = await apply_repo_choices(
        str(super_repo),
        [ProjectRepoChoice(rel_path="libs/core", included=True, read_only=True)],
    )
    assert ro_orphan[0].read_only is True
    assert ro_orphan[0].parent_repo_id is None

    # Invalid branch names are rejected.
    with pytest.raises(RepoConfigError, match="branch"):
        await apply_repo_choices(
            str(super_repo),
            [
                ProjectRepoChoice(rel_path=".", included=True),
                ProjectRepoChoice(rel_path="libs/det", included=True, target="bad..branch"),
            ],
        )

    # Existing invalid submodule target cannot be reused without an explicit valid target.
    bad_existing = ProjectRepo(
        id="libs/det", name="det", rel_path="libs/det", path=str(super_repo / "libs" / "det"),
        kind="submodule", target="bad..branch", parent_repo_id=by_rel["."].id,
    )
    with pytest.raises(RepoConfigError, match="branch"):
        await apply_repo_choices(
            str(super_repo),
            [
                ProjectRepoChoice(rel_path=".", included=True),
                ProjectRepoChoice(rel_path="libs/det", included=True),
            ],
            existing=[bad_existing],
        )


async def test_path_escape_and_foreign_gitdir_guards(tmp_path: Path) -> None:
    root = tmp_path / "wrapper"
    root.mkdir()
    _make_repo(root / "api")
    outside = _make_repo(tmp_path / "outside")
    (root / "sym_out").symlink_to(outside)
    (root / "sym_in").symlink_to(root / "api")

    for bad in ("", "/etc", "../outside", "api/../../outside", "api/.git", "api/.GIT", "api\x00x", "sym_out", "sym_in", "sym_in/sub"):
        with pytest.raises(RepoPathError):
            resolve_repo_path(str(root), bad)

    with pytest.raises(RepoPathError):
        await apply_repo_choices(str(root), [ProjectRepoChoice(rel_path="../outside", included=True)])

    # .gitmodules entry escaping root is ignored by parse_gitmodules.
    (root / "api" / ".gitmodules").write_text(
        '[submodule "evil"]\n\tpath = ../../outside\n\tbranch = main\n'
    )
    assert await parse_gitmodules(str(root.resolve()), "api", str((root / "api").resolve())) == []

    # Child .git file pointing outside the project root is classified as read_only without reading outside.
    foreign = root / "foreign"
    foreign.mkdir()
    (foreign / ".git").write_text(f"gitdir: {outside / '.git'}\n")
    classified = await classify_repo(str(root), "foreign")
    assert classified.kind == "git"
    assert classified.read_only is True
    assert classified.target is None
    assert classified.remote is None

    # Child .git symlink pointing outside the project root is also read_only.
    foreign_link = root / "foreign_link"
    foreign_link.mkdir()
    (foreign_link / ".git").symlink_to(outside / ".git")
    classified_link = await classify_repo(str(root), "foreign_link")
    assert classified_link.kind == "git"
    assert classified_link.read_only is True
    assert classified_link.target is None
    assert classified_link.remote is None

    # Cannot clear read_only on an unwritable repo through apply_repo_choices.
    vendor = _make_repo(root / "vendor")
    os.chmod(vendor / ".git", 0o555)
    try:
        applied = await apply_repo_choices(
            str(root), [ProjectRepoChoice(rel_path="vendor", included=True, read_only=False)]
        )
    finally:
        os.chmod(vendor / ".git", 0o755)
    assert applied[0].read_only is True


async def test_commondir_escape_and_null_byte_guards(tmp_path: Path) -> None:
    root = tmp_path / "wrapper"
    root.mkdir()
    outside = _make_repo(tmp_path / "outside")
    external_git = str(outside / ".git")

    wt_meta = root / "wt-meta"
    wt_meta.mkdir()
    target_file = tmp_path / "common-target"
    target_file.write_text(f"{external_git}\n")
    (wt_meta / "commondir").symlink_to(target_file)
    sym_commondir = root / "sym_commondir"
    sym_commondir.mkdir()
    (sym_commondir / ".git").write_text("gitdir: ../wt-meta\n")

    lnk_meta = root / "lnk-meta"
    lnk_meta.mkdir()
    (lnk_meta / "commondir").write_text(f"{external_git}\n")
    lnk_commondir = root / "lnk_commondir"
    lnk_commondir.mkdir()
    (lnk_commondir / ".git").symlink_to(lnk_meta)

    dir_commondir = root / "dir_commondir"
    (dir_commondir / ".git").mkdir(parents=True)
    (dir_commondir / ".git" / "commondir").write_text(f"{external_git}\n")

    nul_commondir = root / "nul_commondir"
    (nul_commondir / ".git").mkdir(parents=True)
    (nul_commondir / ".git" / "commondir").write_bytes(b"../ok\x00/outside\n")

    multi_commondir = root / "multi_commondir"
    (multi_commondir / ".git").mkdir(parents=True)
    (multi_commondir / ".git" / "commondir").write_text("../ok\n/outside\n")

    for name in ("sym_commondir", "lnk_commondir", "dir_commondir", "nul_commondir", "multi_commondir"):
        repo = await classify_repo(str(root), name)
        assert repo.kind == "git"
        assert repo.read_only is True
        assert repo.target is None
        assert repo.remote is None


async def test_linked_worktree_checks_commondir_writability(tmp_path: Path) -> None:
    wrapper = tmp_path / "wrapper"
    wrapper.mkdir()
    main = _make_repo(wrapper / "main")
    _git(main, "worktree", "add", "-q", "-b", "feat", str(wrapper / "wt"))

    writable = await classify_repo(str(wrapper), "wt")
    assert writable.read_only is False

    objects_dir = main / ".git" / "objects"
    os.chmod(objects_dir, 0o555)
    try:
        readonly = await classify_repo(str(wrapper), "wt")
    finally:
        os.chmod(objects_dir, 0o755)
    assert readonly.read_only is True


async def test_remote_url_sanitizes_case_and_query_secrets(tmp_path: Path) -> None:
    wrapper = tmp_path / "wrapper"
    wrapper.mkdir()
    cases = {
        "upper": "HTTPS://user:ghp_ExampleSecret123456@github.com/org/api.git",
        "query": "https://github.com/org/api.git?token=ghp_ExampleSecret123456",
        "fragment": "https://github.com/org/api.git#section?token=ghp_ExampleSecret123456",
        "scp_query": "git@github.com:org/api.git?token=ghp_ExampleSecret123456",
    }
    for name, url in cases.items():
        _make_repo(wrapper / name, remote=url)
        repo = await classify_repo(str(wrapper), name)
        assert repo.remote == "github.com/org/api"


async def test_gitmodules_invalid_branch_is_dropped(tmp_path: Path) -> None:
    sub_remote = _make_bare_repo(tmp_path / "core.git", branch="main")
    super_repo = _make_repo(tmp_path / "super", branch="main")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub_remote), "libs/core")
    _git(super_repo, "commit", "-qm", "Add core")
    _git(super_repo / "libs" / "core", "checkout", "-q", "--detach", "HEAD")

    gm_path = super_repo / ".gitmodules"
    gm_path.write_text(
        f'[submodule "libs/core"]\n\tpath = libs/core\n\turl = {sub_remote.as_posix()}\n\tbranch = --exec=id\n'
    )
    parsed = await parse_gitmodules(str(super_repo), ".", str(super_repo))
    assert len(parsed) == 1 and parsed[0].branch is None

    discovered = {repo.rel_path: repo for repo in await discover_repos(str(super_repo))}
    assert discovered["libs/core"].target is None

    with pytest.raises(RepoConfigError, match="branch"):
        await apply_repo_choices(
            str(super_repo),
            [
                ProjectRepoChoice(rel_path=".", included=True),
                ProjectRepoChoice(rel_path="libs/core", included=True),
            ],
        )

    gm_path.write_text(
        f'[submodule "libs/core"]\n\tpath = libs/core\n\turl = {sub_remote.as_posix()}\n\tbranch = .\n'
    )
    parsed_dot = await parse_gitmodules(str(super_repo), ".", str(super_repo))
    assert len(parsed_dot) == 1 and parsed_dot[0].branch == "."


async def test_discover_and_choices_avoid_custom_id_collisions(tmp_path: Path) -> None:
    wrapper = tmp_path / "wrapper"
    wrapper.mkdir()
    _make_repo(wrapper / "api")
    _make_repo(wrapper / "app")
    (wrapper / "notes").mkdir()

    existing = [
        ProjectRepo(id="app", name="api", rel_path="api", path=str(wrapper / "api"), kind="git"),
        ProjectRepo(id="other", name="notes", rel_path="notes", path=str(wrapper / "notes"), kind="plain"),
    ]
    found = await discover_repos(str(wrapper), existing=existing)
    by_rel = {repo.rel_path: repo for repo in found}
    assert by_rel["api"].id == "app"
    assert by_rel["app"].id == "app-2"
    assert len({repo.id for repo in found}) == len(found)

    plain_existing = [
        ProjectRepo(id="api", name="notes", rel_path="notes", path=str(wrapper / "notes"), kind="plain"),
    ]
    found_plain = await discover_repos(str(wrapper), existing=plain_existing)
    assert {repo.rel_path: repo.id for repo in found_plain}["api"] == "api-2"

    chosen = await apply_repo_choices(
        str(wrapper),
        [
            ProjectRepoChoice(rel_path="api", included=True),
            ProjectRepoChoice(rel_path="app", included=True),
        ],
        existing=existing,
    )
    assert {repo.rel_path: repo.id for repo in chosen} == {"api": "app", "app": "app-2"}


async def test_select_session_repos_defaults_and_parent_order() -> None:
    parent = ProjectRepo(id="super", name="super", rel_path="super", path="/w/super", kind="git", target="main")
    sub = ProjectRepo(
        id="super/core", name="core", rel_path="super/core", path="/w/super/core",
        kind="submodule", target="main", parent_repo_id="super",
    )
    ro = ProjectRepo(id="vendor", name="vendor", rel_path="vendor", path="/w/vendor", kind="git", read_only=True)
    plain = ProjectRepo(id="notes", name="notes", rel_path="notes", path="/w/notes", kind="plain")
    api = ProjectRepo(id="api", name="api", rel_path="api", path="/w/api", kind="git", target="main")
    repos = [sub, ro, plain, api, parent]

    # Omitted selects writable Git repos and submodules, ordered parent before child.
    default_selected = select_session_repos(repos, None)
    assert [repo.id for repo in default_selected] == ["api", "super", "super/core"]

    # Requesting a submodule without its parent fails.
    with pytest.raises(RepoConfigError, match="parent"):
        select_session_repos(repos, ["super/core"])

    # Requesting a read-only or unknown repo fails.
    with pytest.raises(RepoConfigError, match="read only"):
        select_session_repos(repos, ["vendor"])
    with pytest.raises(RepoConfigError, match="Unknown"):
        select_session_repos(repos, ["missing"])

    # Explicit subset preserves topological order and skips duplicates.
    subset = select_session_repos(repos, ["super/core", "super", "super"])
    assert [repo.id for repo in subset] == ["super", "super/core"]

    # Default selection skips a writable submodule whose parent is read-only.
    ro_parent = parent.model_copy(update={"read_only": True})
    assert [repo.id for repo in select_session_repos([ro_parent, sub, api], None)] == ["api"]


async def test_discover_single_and_empty_folder(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert await discover_repos(str(empty)) == []

    single = _make_repo(tmp_path / "single")
    found = await discover_repos(str(single))
    assert len(found) == 1
    assert found[0].rel_path == "."
    assert found[0].kind == "git"
    assert found[0].target == "main"
