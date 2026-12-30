"""Tests for multi-repo copies, Seatbelt rules, Nets, revert_moved, snapshots, commits, and cleanup."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from hypergravity_server import agent as agent_module
from hypergravity_server import copy_setup, git_merge, git_multi, git_run, git_work, project_config, tools
from hypergravity_server.agent import AgentRunner, ApprovalManager, QuestionManager, SessionBroadcaster
from hypergravity_server.db import Database
from hypergravity_server.files import net as net_module
from hypergravity_server.files import where as where_module
from hypergravity_server.files.hiding import Stream
from hypergravity_server.files.net import Nets
from hypergravity_server.git_run import GitProblem
from hypergravity_server.lmstudio import LMStudioClient
from hypergravity_server.models import ChatMessage, SessionSummary, ToolCallItem
from hypergravity_server.projects import ProjectRepo
from hypergravity_server.starting import remove_folder
from hypergravity_server.work import RepoRecord, WorkRecord
from tests.support.programs import private


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=folder,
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


def _many_repos(wrapper: Path) -> list[Path]:
    # Independent Git directories with the same initial history. Finish all
    # copies before the first repository receives any test secrets.
    first = _make_repo(wrapper / "r00")
    return [first, *(shutil.copytree(first, wrapper / f"r{i:02d}") for i in range(1, 45))]


def _make_bare_repo(folder: Path, *, branch: str = "main") -> Path:
    seed = folder.parent / f"{folder.name}-seed"
    _make_repo(seed, branch=branch)
    _git(folder.parent, "clone", "--bare", "-q", str(seed), str(folder))
    return folder.resolve()


def _trash_of(copy: Path) -> Path:
    return Path(os.environ["HYPERGRAVITY_TRASH"]) / copy.name


def _repo_record(repo: ProjectRepo, folder: str | Path) -> SimpleNamespace:
    return SimpleNamespace(
        id=repo.id,
        name=repo.name,
        rel_path=repo.rel_path,
        path=repo.path,
        kind=repo.kind,
        folder=str(folder),
        target=repo.target,
        remote=repo.remote,
        read_only=repo.read_only,
        parent_repo_id=repo.parent_repo_id,
    )


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = tmp_path / "gitconfig"
    settings.write_text(
        "[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n"
        "[commit]\ngpgsign = false\n"
    )
    trash = tmp_path / "trash"
    trash.mkdir()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "home" / "test.db"))
    monkeypatch.setenv("HYPERGRAVITY_TRASH", str(trash))


# ------------------------------------------------------------------ copies & submodules


async def test_make_multi_copy_layout_setup_and_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    api = _make_repo(wrapper / "api")
    app = _make_repo(wrapper / "app")
    vendor = _make_repo(wrapper / "vendor")
    plain = wrapper / "notes"
    plain.mkdir()
    (plain / "todo.txt").write_text("draft\n")

    (api / "schema.json").write_text('{"ok": true}\n')
    _git(api, "add", "schema.json")
    _git(api, "commit", "-qm", "Add schema")
    (api / ".env").write_text("API_SECRET=AlphaSecretValue99\n")
    (app / ".env").write_text("APP_SECRET=BetaSecretValue88\n")

    seen_setup: list[tuple[str, str]] = []
    real_run_after_make = copy_setup.run_after_make

    async def spy_setup(project_root: str, copy_path: str, **kwargs: object) -> copy_setup.SetupRun:
        seen_setup.append((os.path.realpath(project_root), os.path.realpath(copy_path)))
        return await real_run_after_make(project_root, copy_path, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(copy_setup, "run_after_make", spy_setup)

    repos = [
        ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git", target="main"),
        ProjectRepo(id="app", name="app", rel_path="app", path=str(app), kind="git", target="main"),
        ProjectRepo(id="vendor", name="vendor", rel_path="vendor", path=str(vendor), kind="git", target="main", read_only=True),
        ProjectRepo(id="notes", name="notes", rel_path="notes", path=str(plain), kind="plain"),
    ]
    nets = Nets()
    made = await git_multi.make_multi_copy(str(wrapper), "session-123456", repos, nets=nets)
    copy_root = Path(made.copy_root)

    assert private(copy_root)
    assert set(made.folders) == {"api", "app"}
    assert not (copy_root / "vendor").exists()
    assert not (copy_root / "notes").exists()

    api_copy = Path(made.folders["api"])
    app_copy = Path(made.folders["app"])
    assert api_copy == copy_root.resolve() / "api"
    assert app_copy == copy_root.resolve() / "app"
    # Relative sibling paths resolve inside the same copy root.
    assert (app_copy / ".." / "api" / "schema.json").resolve() == (api_copy / "schema.json").resolve()
    assert (app_copy / ".." / "api" / "schema.json").read_text() == '{"ok": true}\n'

    # copy_setup.run_after_make ran per child repo copy and wrapped bring_keys.
    assert sorted(seen_setup) == sorted([
        (str(api), str(api_copy)),
        (str(app), str(app_copy)),
    ])
    assert (api_copy / ".env").read_text() == "API_SECRET=AlphaSecretValue99\n"
    assert (app_copy / ".env").read_text() == "APP_SECRET=BetaSecretValue88\n"
    assert _git(api, "check-ignore", ".env") == ".env"
    assert _git(app, "check-ignore", ".env") == ".env"

    # Nets scrubbed values learned from every child repo copy.
    assert "AlphaSecretValue99" not in nets.out_of("session-123456", "leak AlphaSecretValue99")
    assert "BetaSecretValue88" not in nets.out_of("session-123456", "leak BetaSecretValue88")

    # Clean removal deletes worktrees and wrapper folder.
    removed = await git_multi.remove_multi_copy(str(copy_root), [_repo_record(r, made.folders.get(r.id, r.path)) for r in repos])
    assert removed is not None and removed.in_trash is False
    assert set(removed.removed) == {"api", "app"}
    assert not copy_root.exists()
    assert plain.exists() and (plain / "todo.txt").read_text() == "draft\n"
    assert vendor.exists()


async def test_make_multi_copy_submodule_from_git_modules_and_rollback(tmp_path: Path) -> None:
    sub_remote = _make_bare_repo(tmp_path / "core.git", branch="main")
    super_repo = _make_repo(tmp_path / "super", branch="main")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-b", "main", str(sub_remote), "libs/core")
    _git(super_repo, "commit", "-qm", "Add core")
    (super_repo / "libs" / "core" / ".env").write_text("SUB_KEY=SubSecretToken77\n")

    super_entry = ProjectRepo(id="super", name="super", rel_path=".", path=str(super_repo), kind="git", target="main")
    sub_entry = ProjectRepo(
        id="libs/core", name="core", rel_path="libs/core", path=str(super_repo / "libs" / "core"),
        kind="submodule", target="main", parent_repo_id="super",
    )

    # Detached opt-in without a branch is refused and rolls back super worktree.
    no_branch = sub_entry.model_copy(update={"target": None})
    with pytest.raises(GitProblem, match="branch"):
        await git_multi.make_multi_copy(str(super_repo), "badsub1", [super_entry, no_branch])
    assert len(_git(super_repo, "worktree", "list").splitlines()) == 1
    assert "hyg/" not in _git(super_repo, "branch")

    # Missing parent is refused.
    with pytest.raises(GitProblem, match="parent"):
        await git_multi.make_multi_copy(str(super_repo), "nopar1", [sub_entry])

    # Valid submodule attaches from super/.git/modules/libs/core.
    made = await git_multi.make_multi_copy(str(super_repo), "goodsub", [super_entry, sub_entry])
    super_copy = Path(made.folders["super"])
    sub_copy = Path(made.folders["libs/core"])
    assert super_copy == Path(made.copy_root).resolve()
    assert sub_copy == super_copy / "libs" / "core"
    pointer = (sub_copy / ".git").read_text().strip()
    assert pointer.startswith(f"gitdir: {(super_repo / '.git' / 'modules' / 'libs' / 'core' / 'worktrees').as_posix()}/")
    assert _git(sub_copy, "symbolic-ref", "--short", "HEAD").startswith("hyg/")
    assert (sub_copy / ".env").read_text() == "SUB_KEY=SubSecretToken77\n"
    assert _git(super_repo / "libs" / "core", "rev-parse", "--show-toplevel") == (super_repo / "libs" / "core").resolve().as_posix()

    # Removing uses the real original submodule folder (not .git/modules/libs), so identical .env stays out of Trash.
    records = [
        _repo_record(super_entry, super_copy),
        _repo_record(sub_entry, sub_copy),
    ]
    removed = await git_multi.remove_multi_copy(made.copy_root, records)
    assert removed is not None
    assert removed.in_trash is False
    assert removed.only_there is None
    assert removed.kept == {}
    assert not super_copy.exists()
    assert len(_git(super_repo, "worktree", "list").splitlines()) == 1
    assert len(_git(super_repo / "libs" / "core", "worktree", "list").splitlines()) == 1
    assert "hyg/" not in _git(super_repo, "branch")
    assert "hyg/" not in _git(super_repo / "libs" / "core", "branch")


# ------------------------------------------------------------------ Nets (cap removed + mid-run learn)


async def test_nets_removes_40_folder_cap_and_learns_mid_run(tmp_path: Path) -> None:
    wrapper = tmp_path / "many"
    wrapper.mkdir()
    folders: list[str] = []
    expected_secrets: list[str] = []
    for idx, repo in enumerate(_many_repos(wrapper)):
        sub = repo / "config" / f"s{idx:02d}"
        sub.mkdir(parents=True)
        secret = f"SecretForRepo{idx:02d}XYZ"
        (sub / ".env").write_text(f"TOKEN={secret}\n")
        folders.append(str(repo))
        expected_secrets.append(secret)

    # Include a read-only repo whose .git/info/exclude cannot be modified.
    ro = _make_repo(wrapper / "ro")
    (ro / ".env").write_text("RO_TOKEN=ReadOnlySecret42\n")
    (ro / ".git" / "info").chmod(0o555)
    try:
        nets = Nets()
        await nets.begin("s-many", *folders, str(ro))
    finally:
        (ro / ".git" / "info").chmod(0o755)

    for secret in (*expected_secrets, "ReadOnlySecret42"):
        assert secret not in nets.out_of("s-many", f"printed {secret}")

    # A secret file created mid-run in a deep subfolder is learned immediately via hear/learn_path.
    late_dir = Path(folders[44]) / "deep" / "nested"
    late_dir.mkdir(parents=True)
    (late_dir / ".env.local").write_text("LATE_KEY=MidRunSecret9876\n")
    (Path(folders[1]) / ".env.extra").write_text("EXTRA_KEY=SecondMidRunSecret55\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ".env").write_text("OUTSIDE_KEY=OutsideMustNotRead99\n")
    (Path(folders[0]) / "escape.env").symlink_to(outside / ".env")

    nets.hear("s-many", {"command": f"cat {late_dir / '.env.local'} config/../.env.extra"})
    nets.learn_path("s-many", str(Path(folders[1]) / ".env.extra"))
    nets.learn_path("s-many", str(Path(folders[0]) / "escape.env"))

    assert "MidRunSecret9876" not in nets.out_of("s-many", "MidRunSecret9876")
    assert "SecondMidRunSecret55" not in nets.out_of("s-many", "SecondMidRunSecret55")
    # Symlink escaping session folders is never read.
    assert "OutsideMustNotRead99" in nets.out_of("s-many", "OutsideMustNotRead99")


# ------------------------------------------------------------------ revert_moved


async def _make_merge_state(tmp_path: Path, name: str = "rev") -> tuple[Path, str, str, list[git_multi.ManifestEntry]]:
    repo = _make_repo(tmp_path / name)
    (repo / "mod.txt").write_text("before\n")
    (repo / "gone.txt").write_text("will go\n")
    (repo / "run.sh").write_text("#!/bin/sh\necho old\n")
    (repo / "run.sh").chmod(0o644)
    (repo / "link").symlink_to("mod.txt")
    (repo / "as_dir").write_text("was file\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Base")
    before_tip = _git(repo, "rev-parse", "HEAD")

    _git(repo, "switch", "-qc", "topic")
    (repo / "mod.txt").write_text("after\n")
    (repo / "gone.txt").unlink()
    (repo / "run.sh").write_text("#!/bin/sh\necho new\n")
    (repo / "run.sh").chmod(0o755)
    (repo / "link").unlink()
    (repo / "link").symlink_to("README.md")
    (repo / "as_dir").unlink()
    (repo / "as_dir").mkdir()
    (repo / "as_dir" / "child.txt").write_text("inside\n")
    (repo / "added" / "deep.txt").parent.mkdir(parents=True)
    (repo / "added" / "deep.txt").write_text("new file\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Topic")
    topic_tip = _git(repo, "rev-parse", "HEAD")

    _git(repo, "switch", "-q", "main")
    after_tip = await git_merge.join(str(repo), before_tip, topic_tip, "Merge topic")
    await git_merge._move_to(str(repo), after_tip)
    manifest = await git_multi.build_manifest(str(repo), before_tip, after_tip)
    return repo, before_tip, after_tip, manifest


async def test_revert_moved_restores_blobs_modes_and_preserves_unrelated(tmp_path: Path) -> None:
    repo, before_tip, after_tip, manifest = await _make_merge_state(tmp_path)

    # Unrelated staged, unstaged, and untracked edits must stay untouched.
    (repo / "staged.txt").write_text("keep staged\n")
    _git(repo, "add", "staged.txt")
    (repo / "README.md").write_text("keep unstaged\n")
    (repo / "notes.txt").write_text("keep untracked\n")

    await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)

    assert _git(repo, "rev-parse", "main") == before_tip
    assert (repo / "mod.txt").read_text() == "before\n"
    assert (repo / "gone.txt").read_text() == "will go\n"
    assert (repo / "run.sh").read_text() == "#!/bin/sh\necho old\n"
    assert not ((repo / "run.sh").lstat().st_mode & 0o100)
    assert (repo / "link").is_symlink() and os.readlink(repo / "link") == "mod.txt"
    assert (repo / "as_dir").is_file() and (repo / "as_dir").read_text() == "was file\n"
    assert not (repo / "added").exists()

    assert _git(repo, "diff", "--cached", "--name-only") == "staged.txt"
    assert (repo / "README.md").read_text() == "keep unstaged\n"
    assert (repo / "notes.txt").read_text() == "keep untracked\n"


async def test_revert_moved_refuses_on_mismatch_move_busy_and_staged(tmp_path: Path) -> None:
    repo, before_tip, after_tip, manifest = await _make_merge_state(tmp_path, "guard")

    # Content mismatch.
    (repo / "mod.txt").write_text("edited\n")
    with pytest.raises(git_multi.RevertError, match="mod.txt"):
        await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)
    assert _git(repo, "rev-parse", "main") == after_tip
    (repo / "mod.txt").write_text("after\n")

    # Mode mismatch.
    (repo / "run.sh").chmod(0o644)
    with pytest.raises(git_multi.RevertError, match="run.sh"):
        await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)
    (repo / "run.sh").chmod(0o755)

    # Deleted file recreated on disk.
    (repo / "gone.txt").write_text("recreated\n")
    with pytest.raises(git_multi.RevertError, match="gone.txt"):
        await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)
    (repo / "gone.txt").unlink()

    # Added file removed on disk.
    (repo / "added" / "deep.txt").unlink()
    with pytest.raises(git_multi.RevertError, match="added/deep.txt"):
        await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)
    (repo / "added" / "deep.txt").write_text("new file\n")

    # Symlink target modified.
    (repo / "link").unlink()
    (repo / "link").symlink_to("gone.txt")
    with pytest.raises(git_multi.RevertError, match="link"):
        await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)
    (repo / "link").unlink()
    (repo / "link").symlink_to("README.md")

    # Staged edit on manifest path (disk reverted back to match blob while index differs).
    (repo / "mod.txt").write_text("staged edit\n")
    _git(repo, "add", "mod.txt")
    (repo / "mod.txt").write_text("after\n")
    with pytest.raises(git_multi.RevertError, match="mod.txt"):
        await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)
    _git(repo, "reset", "-q", "HEAD", "--", "mod.txt")

    # Busy worktree (MERGE_HEAD present).
    (repo / ".git" / "MERGE_HEAD").write_text(f"{before_tip}\n")
    try:
        with pytest.raises(git_multi.RevertError, match="merge or rebase"):
            await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)
    finally:
        (repo / ".git" / "MERGE_HEAD").unlink()

    # Target branch moved forward.
    (repo / "later.txt").write_text("moved\n")
    _git(repo, "add", "later.txt")
    _git(repo, "commit", "-qm", "Moved")
    with pytest.raises(git_multi.RevertError, match="moved"):
        await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)


async def test_revert_moved_without_worktree_and_detached_submodule(tmp_path: Path) -> None:
    repo, before_tip, after_tip, manifest = await _make_merge_state(tmp_path, "nowt")
    _git(repo, "switch", "-q", "--detach", before_tip)
    # No worktree checks out main: CAS update-ref moves main alone.
    await git_multi.revert_moved(str(repo), "main", before_tip, after_tip, manifest)
    assert _git(repo, "rev-parse", "main") == before_tip

    # Detached HEAD revert works with is_detached=True.
    _git(repo, "checkout", "-q", "--detach", after_tip)
    await git_multi.revert_moved(str(repo), "HEAD", before_tip, after_tip, manifest, is_detached=True)
    assert _git(repo, "rev-parse", "HEAD") == before_tip
    assert (repo / "mod.txt").read_text() == "before\n"
    assert subprocess.run(["git", "symbolic-ref", "--quiet", "HEAD"], cwd=repo, capture_output=True).returncode != 0


# ------------------------------------------------------------------ tools.py sandbox, previews, git_status/diff


@pytest.mark.skipif(sys.platform != "darwin", reason="Only macOS has sandbox-exec")
async def test_tools_sandbox_denies_read_only_and_child_git_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sub_remote = _make_bare_repo(tmp_path / "core.git", branch="main")
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    super_repo = _make_repo(wrapper / "super")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-b", "main", str(sub_remote), "libs/core")
    _git(super_repo, "commit", "-qm", "Add core")
    vendor = _make_repo(wrapper / "vendor")

    super_entry = ProjectRepo(id="super", name="super", rel_path="super", path=str(super_repo), kind="git", target="main")
    sub_entry = ProjectRepo(
        id="super/core", name="core", rel_path="super/libs/core", path=str(super_repo / "libs" / "core"),
        kind="submodule", target="main", parent_repo_id="super",
    )
    made = await git_multi.make_multi_copy(str(wrapper), "sbx123", [super_entry, sub_entry])
    copy_root = Path(made.copy_root)

    # Always denies read_only realpath even when is_alone=False and even under unrestricted.
    for policy in ("workspace", "unrestricted"):
        profile = tools._build_sandbox_profile(copy_root, policy, is_alone=False, read_only_paths=[vendor])
        assert f'(subpath "{vendor}")' in profile

    # When is_alone=True, denies child .git, linked worktree gitdir, and .git/modules.
    alone_profile = tools._build_sandbox_profile(
        copy_root,
        "workspace",
        is_alone=True,
        read_only_paths=[vendor],
        git_paths=[super_repo / ".git" / "modules"],
    )
    assert f'(subpath "{vendor}")' in alone_profile
    assert f'(literal "{copy_root.resolve() / "super" / ".git"}")' in alone_profile
    assert f'(literal "{copy_root.resolve() / "super" / "libs" / "core" / ".git"}")' in alone_profile
    assert f'(subpath "{super_repo / ".git" / "modules"}")' in alone_profile
    sub_gitdir = _git(copy_root / "super" / "libs" / "core", "rev-parse", "--path-format=absolute", "--git-dir")
    assert f'(subpath "{sub_gitdir}")' in alone_profile

    if sys.platform == "darwin":
        monkeypatch.delenv("HYPERGRAVITY_DISABLE_SANDBOX", raising=False)
        monkeypatch.setattr(tools, "_probe_sandbox_exec", lambda: True)
        cmd_prof = tools.command_profile("unrestricted", copy_root, read_only_paths=[vendor])
        assert cmd_prof is not None
        assert f'(subpath "{vendor}")' in cmd_prof

        monkeypatch.setenv("HYPERGRAVITY_DISABLE_SANDBOX", "1")
        for policy in ("unrestricted", "workspace"):
            with pytest.raises(tools.WorkspaceSecurityError, match="read-only"):
                tools.command_profile(policy, copy_root, read_only_paths=[vendor])

        monkeypatch.delenv("HYPERGRAVITY_DISABLE_SANDBOX", raising=False)
        monkeypatch.setattr(tools, "_probe_sandbox_exec", lambda: False)
        for policy in ("unrestricted", "workspace"):
            with pytest.raises(tools.WorkspaceSecurityError, match="read-only"):
                tools.command_profile(policy, copy_root, read_only_paths=[vendor])


def test_previews_reject_read_only_paths(tmp_path: Path) -> None:
    wrapper = tmp_path / "harbor"
    vendor = wrapper / "vendor"
    vendor.mkdir(parents=True)
    (vendor / "lib.py").write_text("x = 1\n")
    api = wrapper / "api"
    api.mkdir(parents=True)
    (api / "ok.py").write_text("y = 2\n")

    with pytest.raises(tools.WorkspaceSecurityError, match="read only"):
        tools.preview_edit_file(wrapper, "vendor/lib.py", "x = 1", "x = 2", read_only_paths=[vendor])
    with pytest.raises(tools.WorkspaceSecurityError, match="read only"):
        tools.preview_write_file(wrapper, "vendor/lib.py", "x = 2", read_only_paths=[vendor])
    with pytest.raises(tools.WorkspaceSecurityError, match="read only"):
        tools.preview_write_file(wrapper, "vendor/new.py", "z = 3", read_only_paths=[vendor])
    if sys.platform == "darwin":
        with pytest.raises(tools.WorkspaceSecurityError, match="read only"):
            tools.preview_write_file(wrapper, "Vendor/new.py", "z = 3", read_only_paths=[vendor])

    # Writable sibling succeeds.
    assert tools.preview_edit_file(wrapper, "api/ok.py", "y = 2", "y = 3", read_only_paths=[vendor]).mutation_plan is not None


async def test_git_status_and_diff_route_over_work_record_repos(tmp_path: Path) -> None:
    sub_remote = _make_bare_repo(tmp_path / "core.git", branch="main")
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    super_repo = _make_repo(wrapper / "super")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-b", "main", str(sub_remote), "libs/core")
    _git(super_repo, "commit", "-qm", "Add core")
    (super_repo / "README.md").write_text("super edited\n")
    (super_repo / "libs" / "core" / "README.md").write_text("core edited\n")
    (super_repo / ".env").write_text("API_KEY=TopSecretEnvValue\n")
    _git(super_repo, "add", ".env")
    _git(super_repo, "commit", "-qm", "Track env")
    (super_repo / ".env").write_text("API_KEY=NewSecretEnvValue\n")
    vendor = _make_repo(wrapper / "vendor")
    plain = wrapper / "notes"
    plain.mkdir()

    repos = [
        _repo_record(ProjectRepo(id="super", name="super", rel_path="super", path=str(super_repo), kind="git"), super_repo),
        _repo_record(ProjectRepo(id="core", name="core", rel_path="super/libs/core", path=str(super_repo / "libs/core"), kind="submodule", parent_repo_id="super"), super_repo / "libs/core"),
        _repo_record(ProjectRepo(id="vendor", name="vendor", rel_path="vendor", path=str(vendor), kind="git", read_only=True), vendor),
        _repo_record(ProjectRepo(id="notes", name="notes", rel_path="notes", path=str(plain), kind="plain"), plain),
    ]

    status = await tools.git_status(wrapper, repos=repos)
    assert "=== super ===" in status
    assert "=== core (super/libs/core) ===" in status
    assert "=== vendor (read only) ===" in status
    assert "notes" not in status

    diff = await tools.git_diff(wrapper, repos=repos)
    assert "=== super ===" in diff and "super edited" in diff
    assert "=== core (super/libs/core) ===" in diff and "core edited" in diff
    assert "NewSecretEnvValue" not in diff and "TopSecretEnvValue" not in diff

    # Targeted diff routes to the deepest matching repository (submodule over superproject).
    core_diff = await tools.git_diff(wrapper, path="super/libs/core/README.md", repos=repos)
    assert "core edited" in core_diff and "super edited" not in core_diff
    assert await tools.git_diff(wrapper, path="notes", repos=repos) == "(no diff)"
    assert "read only" in await tools.git_diff(wrapper, path="vendor/README.md", repos=repos)

    # Single-repo output stays unchanged when repos has 0 or 1 item.
    single = await tools.git_status(super_repo, repos=[repos[0]])
    assert single == await tools.git_status(super_repo)


# ------------------------------------------------------------------ commits (submodules first)


async def test_commit_multi_commits_submodules_first_and_handles_partial(tmp_path: Path) -> None:
    sub_remote = _make_bare_repo(tmp_path / "core.git", branch="main")
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    super_repo = _make_repo(wrapper / "super")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-b", "main", str(sub_remote), "libs/core")
    _git(super_repo, "commit", "-qm", "Add core")
    _git(super_repo / "libs" / "core", "switch", "-q", "main")
    api = _make_repo(wrapper / "api")
    bad = _make_repo(wrapper / "bad")

    (super_repo / "libs" / "core" / "README.md").write_text("sub change\n")
    (api / "README.md").write_text("api change\n")
    (bad / ".env").write_text("TOKEN=1\n")

    repos = [
        _repo_record(ProjectRepo(id="super", name="super", rel_path="super", path=str(super_repo), kind="git"), super_repo),
        _repo_record(ProjectRepo(id="core", name="core", rel_path="super/libs/core", path=str(super_repo / "libs/core"), kind="submodule", parent_repo_id="super"), super_repo / "libs/core"),
        _repo_record(ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git"), api),
        _repo_record(ProjectRepo(id="bad", name="bad", rel_path="bad", path=str(bad), kind="git"), bad),
    ]
    res = await git_multi.commit_multi(
        repos,
        {"super": "Bump core", "core": "Update core", "api": "Update api", "bad": "Oops"},
    )
    assert set(res.commits) == {"core", "super", "api"}
    assert "bad" in res.failed and "secrets" in res.failed["bad"]
    assert _git(super_repo, "rev-parse", "HEAD:libs/core") == res.commits["core"]

    # If a submodule fails, its superproject is blocked instead of committing a stale gitlink.
    (super_repo / "libs" / "core" / ".env").write_text("SECRET=1\n")
    (super_repo / "README.md").write_text("outer\n")
    blocked = await git_multi.commit_multi(repos, {"super": "Outer", "core": "Inner"})
    assert blocked.commits == {}
    assert "core" in blocked.failed
    assert "super" in blocked.failed and "core" in blocked.failed["super"]


# ------------------------------------------------------------------ snapshots & restore


async def test_multi_snapshot_restore_and_undo_refs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    api = _make_repo(wrapper / "api")
    app = _make_repo(wrapper / "app")
    plain = wrapper / "notes"
    plain.mkdir()
    (plain / "doc.txt").write_text("v1\n")
    ro = _make_repo(wrapper / "vendor")

    repos = [
        _repo_record(ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git"), api),
        _repo_record(ProjectRepo(id="app", name="app", rel_path="app", path=str(app), kind="git"), app),
        _repo_record(ProjectRepo(id="notes", name="notes", rel_path="notes", path=str(plain), kind="plain"), plain),
        _repo_record(ProjectRepo(id="vendor", name="vendor", rel_path="vendor", path=str(ro), kind="git", read_only=True), ro),
    ]

    taken = await git_multi.take_multi_snapshot(repos, "s1", "m1")
    assert set(taken) == {"api", "app", "notes"} and all(taken.values())

    (api / "README.md").write_text("api v2\n")
    (app / "new.txt").write_text("app new\n")
    (plain / "doc.txt").write_text("v2\n")

    preview = await git_multi.look_back_multi(repos, "s1", "m1")
    assert {f.path: f.change for f in preview.files} == {
        "api/README.md": "back",
        "app/new.txt": "removed",
        "notes/doc.txt": "back",
    }

    # Missing snapshot aborts before touching any repo.
    with pytest.raises(GitProblem, match="api"):
        await git_multi.go_back_multi(repos, "s1", "missing")
    assert (api / "README.md").read_text() == "api v2\n"

    # Partial failure in phase 2 still leaves undo refs saved in EVERY repo.
    real_apply = git_work._apply_restore
    failed_once = False

    async def fail_app(folder: str, found: git_work.Restore, then: str) -> None:
        nonlocal failed_once
        if not failed_once and Path(folder).resolve() == app.resolve():
            failed_once = True
            raise GitProblem("disk full")
        await real_apply(folder, found, then)

    monkeypatch.setattr(git_work, "_apply_restore", fail_app)
    partial = await git_multi.go_back_multi(repos, "s1", "m1")
    errors = {entry.repo_id: entry.error for entry in partial.repos if entry.error}
    assert errors == {"app": "disk full"}
    assert _git(api, "rev-parse", "--verify", "refs/hypergravity/s1/undo")
    assert _git(app, "rev-parse", "--verify", "refs/hypergravity/s1/undo")

    # Manual undo right after a partial restore reverts the repos that moved back to v2.
    monkeypatch.setattr(git_work, "_apply_restore", real_apply)
    await git_multi.go_back_multi(repos, "s1", "undo")
    assert (api / "README.md").read_text() == "api v2\n"
    assert (app / "new.txt").exists()
    assert (plain / "doc.txt").read_text() == "v2\n"

    # Retry succeeds across all repos and undo flips everything back.
    restored = await git_multi.go_back_multi(repos, "s1", "m1")
    assert all(entry.error is None for entry in restored.repos)
    assert (api / "README.md").read_text() == "api\n"
    assert not (app / "new.txt").exists()
    assert (plain / "doc.txt").read_text() == "v1\n"

    # A repeated restore with nothing left to change keeps the last real Undo.
    again = await git_multi.go_back_multi(repos, "s1", "m1")
    assert not again.files and all(entry.error is None for entry in again.repos)
    await git_multi.go_back_multi(repos, "s1", "undo")
    assert (api / "README.md").read_text() == "api v2\n"
    assert (app / "new.txt").exists()
    assert (plain / "doc.txt").read_text() == "v2\n"

    await git_multi.forget_multi_snapshots(repos, "s1")
    assert not git_work._store_of(plain).exists()


# ------------------------------------------------------------------ cleanup (trash + duplicate names + guards)


async def test_remove_multi_copy_trashes_wrapper_for_duplicate_basenames_and_refuses_dirty(tmp_path: Path) -> None:
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    web_a = _make_repo(wrapper / "apps" / "web")
    web_b = _make_repo(wrapper / "marketing" / "web")
    for repo in (web_a, web_b):
        (repo / ".gitignore").write_text("build/\nnode_modules/\n")
        _git(repo, "add", ".gitignore")
        _git(repo, "commit", "-qm", "Ignore")

    repos = [
        ProjectRepo(id="apps/web", name="apps/web", rel_path="apps/web", path=str(web_a), kind="git", target="main"),
        ProjectRepo(id="marketing/web", name="marketing/web", rel_path="marketing/web", path=str(web_b), kind="git", target="main"),
    ]
    made = await git_multi.make_multi_copy(str(wrapper), "dup123", repos)
    copy_root = Path(made.copy_root)
    records = [_repo_record(r, made.folders[r.id]) for r in repos]

    # Dirty repo blocks removal of ALL repos.
    (Path(made.folders["marketing/web"]) / "README.md").write_text("dirty\n")
    assert await git_multi.why_keep_multi_copy(str(copy_root), records) is not None
    assert await git_multi.remove_multi_copy(str(copy_root), records) is None
    assert Path(made.folders["apps/web"]).exists()
    (Path(made.folders["marketing/web"]) / "README.md").write_text("web\n")

    # Unique ignored files in both duplicate-named repos move the wrapper to Trash cleanly.
    for key in ("apps/web", "marketing/web"):
        dest = Path(made.folders[key])
        (dest / "build").mkdir()
        (dest / "build" / "notes.txt").write_text(f"unique {key}\n")
        (dest / "node_modules" / "pkg").mkdir(parents=True)
        (dest / "node_modules" / "pkg" / "index.js").write_text("x\n")

    removed = await git_multi.remove_multi_copy(str(copy_root), records)
    assert removed is not None and removed.in_trash is True
    assert not copy_root.exists()
    trashed = _trash_of(copy_root)
    assert (trashed / "apps" / "web" / "build" / "notes.txt").read_text() == "unique apps/web\n"
    assert (trashed / "marketing" / "web" / "build" / "notes.txt").read_text() == "unique marketing/web\n"
    assert not (trashed / "apps" / "web" / "node_modules").exists()
    assert len(_git(web_a, "worktree", "list").splitlines()) == 1
    assert len(_git(web_b, "worktree", "list").splitlines()) == 1


# ------------------------------------------------------------------ agent.py wiring


async def test_agent_notes_all_repos_and_learns_mid_run_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    api = _make_repo(wrapper / "api")
    app = _make_repo(wrapper / "app")
    vendor = _make_repo(wrapper / "vendor")
    foreign = _make_repo(tmp_path / "foreign")
    (api / ".env").write_text("API_KEY=InitialApiSecret11\n")
    (app / ".env").write_text("APP_KEY=InitialAppSecret22\n")
    (vendor / ".env").write_text("VENDOR_KEY=VendorReadOnlySecret33\n")
    (foreign / ".env").write_text("FOREIGN_KEY=ForeignSecret44\n")
    vendor_exclude = vendor / ".git" / "info" / "exclude"
    exclude_before = vendor_exclude.read_text() if vendor_exclude.exists() else ""

    repos = [
        _repo_record(ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git"), api),
        _repo_record(ProjectRepo(id="app", name="app", rel_path="app", path=str(app), kind="git"), app),
        _repo_record(ProjectRepo(id="vendor", name="vendor", rel_path="vendor", path=str(vendor), kind="git", read_only=True), vendor),
    ]
    db = Database(tmp_path / "home" / "test.db")
    await db.init()
    agent = AgentRunner(
        db=db,
        lmstudio=LMStudioClient("http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    noted_mock = AsyncMock()
    agent.keeper = SimpleNamespace(
        record_of=lambda _sid: SimpleNamespace(repos=repos, project=str(wrapper)),
        before_message=AsyncMock(),
        noted=noted_mock,
    )  # type: ignore[assignment]

    session = SessionSummary(
        id="sess-multi-1",
        title="Multi",
        workspace_path=str(wrapper),
        agent_id="local",
        model_id="m",
        created_at="2026-12-26T00:00:00Z",
        updated_at="2026-12-26T00:00:00Z",
    )
    # Spy on git_run.run and where.py helpers during _note_files with vendor inside wrapper.
    vendor_real = os.path.realpath(vendor)
    git_cwds: list[str] = []
    git_trace: list[tuple[list[str], str, object]] = []
    real_git_run = git_run.run
    real_where_run = where_module.run
    real_where_ask = where_module.ask
    real_net_ask = net_module.ask
    real_multi_snap = agent_module.take_multi_snapshot
    snap_results: list[object] = []

    def _record_cwd(folder: object) -> None:
        resolved = os.path.realpath(str(folder))
        if resolved == vendor_real or Path(resolved).is_relative_to(Path(vendor_real)):
            git_cwds.append(resolved)

    async def _spy_git_run(argv: list[str], folder: object, *args: object, **kw: object) -> tuple[int, str, str]:
        _record_cwd(folder)
        try:
            res = await real_git_run(argv, folder, *args, **kw)  # type: ignore[arg-type]
        except BaseException as exc:
            git_trace.append((list(argv), str(folder), repr(exc)))
            raise
        if res[0] != 0 or "update-ref" in argv or "rev-parse" in argv:
            git_trace.append((list(argv), str(folder), (res[0], res[1].strip(), res[2].strip())))
        return res

    async def _spy_where_run(argv: list[str], folder: object, *args: object, **kw: object) -> tuple[int, str, str]:
        _record_cwd(folder)
        return await real_where_run(argv, folder, *args, **kw)  # type: ignore[arg-type]

    async def _spy_where_ask(folder: object, *args: str, **kw: object) -> str | None:
        _record_cwd(folder)
        return await real_where_ask(folder, *args, **kw)  # type: ignore[arg-type]

    async def _spy_net_ask(folder: object, *args: str, **kw: object) -> str | None:
        _record_cwd(folder)
        return await real_net_ask(folder, *args, **kw)  # type: ignore[arg-type]

    async def _spy_multi_snap(*args: object, **kw: object) -> dict[str, str | None]:
        res = await real_multi_snap(*args, **kw)  # type: ignore[arg-type]
        snap_results.append(res)
        return res

    monkeypatch.setattr(git_run, "run", _spy_git_run)
    monkeypatch.setattr(where_module, "run", _spy_where_run)
    monkeypatch.setattr(where_module, "ask", _spy_where_ask)
    monkeypatch.setattr(net_module, "ask", _spy_net_ask)
    monkeypatch.setattr(agent_module, "take_multi_snapshot", _spy_multi_snap)

    with caplog.at_level("INFO"):
        await agent._note_files(session, "msg-1", begins_run=True)

    assert git_cwds == []
    check_api = subprocess.run(
        ["git", "rev-parse", "--verify", "refs/hypergravity/sess-multi-1/msg-1"],
        cwd=api,
        capture_output=True,
        text=True,
    )
    assert check_api.returncode == 0 and check_api.stdout.strip(), (
        f"rc={check_api.returncode} out={check_api.stdout!r} err={check_api.stderr!r} "
        f"snaps={snap_results!r} noted={noted_mock.call_args_list!r} "
        f"logs={[r.getMessage() for r in caplog.records]!r} trace={git_trace!r}"
    )
    assert _git(app, "rev-parse", "--verify", "refs/hypergravity/sess-multi-1/msg-1")
    noted_mock.assert_awaited_with(session.id, True)
    assert "InitialApiSecret11" not in agent.nets.out_of(session.id, "InitialApiSecret11")
    assert "InitialAppSecret22" not in agent.nets.out_of(session.id, "InitialAppSecret22")
    assert "VendorReadOnlySecret33" not in agent.nets.out_of(session.id, "VendorReadOnlySecret33")
    exclude_after = vendor_exclude.read_text() if vendor_exclude.exists() else ""
    assert exclude_after == exclude_before
    assert ".env" not in exclude_after
    ro_paths, git_paths, sec_repos = agent._repo_security(session)
    assert str(vendor) in ro_paths
    assert str(api / ".git") in git_paths
    assert sec_repos is not None and len(sec_repos) == 3

    # make_multi_copy passes read_only_folders so external read-only repos are learned without Git.
    foreign_real = os.path.realpath(foreign)
    copy_git_cwds: list[str] = []

    async def _spy_foreign_run(argv: list[str], cwd: object, *args: object, **kw: object) -> tuple[int, str, str]:
        resolved = os.path.realpath(str(cwd))
        if resolved == foreign_real or Path(resolved).is_relative_to(Path(foreign_real)):
            copy_git_cwds.append(resolved)
        return await real_git_run(argv, cwd, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(git_run, "run", _spy_foreign_run)
    foreign_rec = ProjectRepo(id="foreign", name="foreign", rel_path="foreign", path=str(foreign), kind="git", read_only=True)
    api_rec = ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git", target="main")
    copy_nets = Nets()
    made = await git_multi.make_multi_copy(str(wrapper), "ro-ext-1", [api_rec, foreign_rec], nets=copy_nets)
    try:
        assert copy_git_cwds == []
        assert "ForeignSecret44" not in copy_nets.out_of("ro-ext-1", "ForeignSecret44")
    finally:
        await git_multi.remove_multi_copy(made.copy_root, [_repo_record(api_rec, made.folders["api"]), _repo_record(foreign_rec, foreign)])

    # Nets.begin never invokes git on read_only_folders.
    asked_folders: list[str] = []

    async def _spy_ask(folder: str, *args: str, **kw: object) -> str | None:
        asked_folders.append(os.path.realpath(folder))
        return await real_net_ask(folder, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(net_module, "ask", _spy_ask)
    await agent.nets.begin("sess-ro-only", read_only_folders=[str(foreign)])
    assert foreign_real not in asked_folders
    assert "ForeignSecret44" not in agent.nets.out_of("sess-ro-only", "ForeignSecret44")

    # Partial snapshot failure marks message non-restorable.
    real_take_snapshot = git_work.take_snapshot

    async def _fail_app_snap(folder: str, sid: str, name: str) -> str | None:
        if os.path.realpath(folder) == os.path.realpath(app):
            raise GitProblem("snapshot failed")
        return await real_take_snapshot(folder, sid, name)

    monkeypatch.setattr(git_work, "take_snapshot", _fail_app_snap)
    await agent._note_files(session, "msg-2", begins_run=True)
    noted_mock.assert_awaited_with(session.id, False)

    # forget_multi_snapshots skips read_only repos.
    forgotten: list[str] = []

    async def _spy_forget(folder: str, sid: str) -> None:
        forgotten.append(os.path.realpath(folder))

    monkeypatch.setattr(git_work, "forget_snapshots", _spy_forget)
    await git_multi.forget_multi_snapshots(repos, session.id)
    assert os.path.realpath(vendor) not in forgotten
    assert os.path.realpath(api) in forgotten
    assert os.path.realpath(app) in forgotten


async def test_remove_multi_copy_refuses_staged_and_deleted_submodule_gitlink(tmp_path: Path) -> None:
    sub_remote = _make_bare_repo(tmp_path / "core.git", branch="main")
    super_repo = _make_repo(tmp_path / "super", branch="main")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-b", "main", str(sub_remote), "libs/core")
    _git(super_repo, "commit", "-qm", "Add core")

    super_entry = ProjectRepo(id="super", name="super", rel_path=".", path=str(super_repo), kind="git", target="main")
    sub_entry = ProjectRepo(
        id="libs/core", name="core", rel_path="libs/core", path=str(super_repo / "libs" / "core"),
        kind="submodule", target="main", parent_repo_id="super",
    )
    made = await git_multi.make_multi_copy(str(super_repo), "staged1", [super_entry, sub_entry])
    super_copy = Path(made.folders["super"])
    sub_copy = Path(made.folders["libs/core"])
    records = [_repo_record(super_entry, super_copy), _repo_record(sub_entry, sub_copy)]

    # Advance libs/core with C2 already on main, then stage gitlink update in super.
    (sub_copy / "c2.txt").write_text("c2\n")
    _git(sub_copy, "add", "c2.txt")
    _git(sub_copy, "commit", "-qm", "C2")
    c2_sha = _git(sub_copy, "rev-parse", "HEAD")
    _git(super_repo, f"--git-dir={super_repo / '.git' / 'modules' / 'libs' / 'core'}", "update-ref", "refs/heads/main", c2_sha)
    _git(super_copy, "add", "libs/core")

    assert await git_multi.why_keep_multi_copy(made.copy_root, records) == "super has uncommitted changes"
    assert await git_multi.remove_multi_copy(made.copy_root, records) is None
    assert await git_multi.remove_multi_copy(made.copy_root, records, has_landed=True, always_trash=True) is None
    assert super_copy.exists() and sub_copy.exists()
    assert not _trash_of(Path(made.copy_root)).exists()
    assert _git(super_copy, "symbolic-ref", "--short", "HEAD").startswith("hyg/")
    assert _git(sub_copy, "symbolic-ref", "--short", "HEAD").startswith("hyg/")

    # Staged deletion (`D `) also blocks removal.
    _git(super_copy, "reset", "-q", "HEAD", "--", "libs/core")
    _git(super_copy, "rm", "--cached", "-q", "libs/core")
    assert await git_multi.why_keep_multi_copy(made.copy_root, records, has_landed=True) == "super has uncommitted changes"
    assert await git_multi.remove_multi_copy(made.copy_root, records, has_landed=True, always_trash=True) is None
    assert super_copy.exists() and sub_copy.exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="Only for a disk of a Mac are the two spellings of é one name")
async def test_revert_moved_detects_nfd_recreated_deleted_file(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "nfd")
    nfc_name = "caf\u00e9.txt"
    nfd_name = unicodedata.normalize("NFD", nfc_name)
    (repo / nfc_name).write_text("original\n")
    _git(repo, "add", nfc_name)
    _git(repo, "commit", "-qm", "Add cafe")
    before = _git(repo, "rev-parse", "HEAD")

    _git(repo, "rm", "-q", nfc_name)
    _git(repo, "commit", "-qm", "Delete cafe")
    after = _git(repo, "rev-parse", "HEAD")
    manifest = await git_multi.build_manifest(str(repo), before, after)

    (repo / nfd_name).write_text("recreated\n")
    mismatched = await git_multi.verify_manifest(repo, manifest, side="after")
    assert nfc_name in mismatched
    with pytest.raises(git_multi.RevertError):
        await git_multi.revert_moved(str(repo), "main", before, after, manifest)
    assert _git(repo, "rev-parse", "HEAD") == after
    assert (repo / nfd_name).read_text() == "recreated\n"


async def test_revert_moved_cas_rollback_prunes_empty_dir_for_file_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "casdir")
    (repo / "a").mkdir()
    (repo / "a" / "b.txt").write_text("nested\n")
    _git(repo, "add", "a/b.txt")
    _git(repo, "commit", "-qm", "Dir a")
    before = _git(repo, "rev-parse", "HEAD")

    _git(repo, "rm", "-qr", "a")
    (repo / "a").write_text("file a\n")
    _git(repo, "add", "a")
    _git(repo, "commit", "-qm", "File a")
    after = _git(repo, "rev-parse", "HEAD")
    manifest = await git_multi.build_manifest(str(repo), before, after)

    real_ask = git_multi.ask

    async def _race_ask(folder: str | Path, *args: str, **kw: object) -> str | None:
        if "update-ref" in args:
            # Simulate target branch moving in the CAS window.
            (Path(folder) / "other.txt").write_text("moved\n")
            _git(Path(folder), "add", "other.txt")
            _git(Path(folder), "commit", "-qm", "Concurrent move")
            return None
        return await real_ask(folder, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(git_multi, "ask", _race_ask)
    with pytest.raises(git_multi.RevertError, match="moved"):
        await git_multi.revert_moved(str(repo), "main", before, after, manifest)

    assert (repo / "a").is_file()
    assert (repo / "a").read_text() == "file a\n"
    assert not (repo / "a" / "b.txt").exists()
    staged_a = _git(repo, "ls-files", "--stage", "a")
    assert staged_a.startswith("100644 ")


async def test_nets_hear_parses_delimiters_and_quoted_paths(tmp_path: Path) -> None:
    wrapper = tmp_path / "hear"
    (wrapper / "api" / "sub").mkdir(parents=True)
    (wrapper / "api" / "my dir").mkdir(parents=True)
    (wrapper / ".env").write_text("ROOT_KEY=RootHearSecret1\n")
    (wrapper / "api" / "sub" / ".env").write_text("SUB_KEY=SubHearSecret2\n")
    (wrapper / "api" / "my dir" / ".env").write_text("SP_KEY=SpaceHearSecret3\n")

    nets = Nets()
    await nets.begin("h1", str(wrapper))
    nets.hear("h1", {"command": "--env-file=.env"})
    nets.hear("h1", {"command": "ENV_FILE=api/sub/.env"})
    nets.hear("h1", {"command": "python -c \"open('api/sub/.env','w')\""})
    nets.hear("h1", {"command": 'cat "api/my dir/.env"'})
    nets.hear("h1", {"command": "cp x,api/sub/.env && bind:api/sub/.env"})

    assert "RootHearSecret1" not in nets.out_of("h1", "RootHearSecret1")
    assert "SubHearSecret2" not in nets.out_of("h1", "SubHearSecret2")
    assert "SpaceHearSecret3" not in nets.out_of("h1", "SpaceHearSecret3")


async def test_agent_mid_run_delta_scrubbing_and_forwarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    api = _make_repo(wrapper / "api")
    vendor = _make_repo(wrapper / "vendor")
    record = WorkRecord(project=str(wrapper), folder=str(wrapper), repos=[
        RepoRecord(id="api", name="api", rel_path="api", path=str(api), folder=str(api)),
        RepoRecord(id="vendor", name="vendor", rel_path="vendor", path=str(vendor), folder=str(vendor), read_only=True),
    ])
    session = SessionSummary(
        id="sess-run-1",
        title="Run",
        workspace_path=str(wrapper),
        agent_id="local",
        model_id="m",
        agent_mode="auto",
        created_at="2026-12-26T00:00:00Z",
        updated_at="2026-12-26T00:00:00Z",
    )
    fake_db = SimpleNamespace(
        get_session=AsyncMock(return_value=session),
        update_message=AsyncMock(),
        create_approval=AsyncMock(),
        cancel_approval=AsyncMock(),
        list_messages=AsyncMock(return_value=[]),
    )
    events: list[dict[str, object]] = []
    broadcaster = SessionBroadcaster()

    async def _capture(_sid: str, event: dict[str, object]) -> None:
        events.append(event)

    monkeypatch.setattr(broadcaster, "broadcast", _capture)
    agent = AgentRunner(
        db=fake_db,  # type: ignore[arg-type]
        lmstudio=LMStudioClient("http://127.0.0.1:9"),
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    agent.keeper = SimpleNamespace(
        record_of=lambda _sid: record,
        _wait_record_taint_tasks=AsyncMock(),
        tainted_by=lambda _sid: [],
        is_rule_session_async=AsyncMock(return_value=False),
        is_rule_session=lambda _sid: False,
        is_always_allowed=lambda *_: False,
    )  # type: ignore[assignment]
    await agent.nets.begin(session.id, str(wrapper), str(api), read_only_folders=[str(vendor)])

    msg = ChatMessage(
        id="m1", session_id=session.id, role="assistant", content="",
        agent_mode="auto", created_at="2026-12-26T00:00:00Z",
    )
    cmd_tc = ToolCallItem(
        id="tc-cmd",
        name="run_command",
        arguments_json=json.dumps({
            "command": "mkdir -p api/new && printf 'MID_KEY=MidRunSecret99\\n' > api/new/.env && cat api/new/.env"
        }),
        status="running",
    )
    class _DeltaScrubber:
        def __init__(self, values: object) -> None:
            self._stream = Stream(values)  # type: ignore[arg-type]

        def feed(self, piece: str) -> str:
            return self._stream.next(piece)

        def flush(self) -> str:
            return self._stream.rest()

    await agent._execute_single_tool_call(
        session_id=session.id,
        run_id="r1",
        assistant_msg=msg,
        tc=cmd_tc,
        scrub_text=lambda text: agent.nets.out_of(session.id, text),
        delta_scrubber_factory=lambda: _DeltaScrubber(agent.nets._of[session.id].values),
    )
    assert "MidRunSecret99" not in cmd_tc.output
    deltas = "".join(str(e.get("delta") or "") for e in events if e.get("type") == "tool_output_delta")
    assert "MidRunSecret99" not in deltas

    # Verify read_only_paths, git_paths, and repos forwarding across tools.
    expected_ro, expected_git, expected_repos = agent._repo_security(session)
    seen_preview: list[tuple[str, object]] = []
    seen_exec: list[tuple[str, dict[str, object]]] = []
    real_preview = agent_module.build_tool_preview
    real_exec = agent_module.execute_tool_detailed

    def _spy_preview(*args: object, **kwargs: object) -> object:
        seen_preview.append((str(args[1]), kwargs.get("read_only_paths")))
        return real_preview(*args, **kwargs)  # type: ignore[arg-type]

    async def _spy_exec(*args: object, **kwargs: object) -> object:
        seen_exec.append((str(args[1]), dict(kwargs)))
        return await real_exec(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(agent_module, "build_tool_preview", _spy_preview)
    monkeypatch.setattr(agent_module, "execute_tool_detailed", _spy_exec)

    for tool_id, tool_name, payload in (
        ("tc-edit", "edit_file", {"path": "api/README.md", "old_text": "api", "new_text": "api2"}),
        ("tc-write", "write_file", {"path": "api/note.txt", "content": "ok\n"}),
        ("tc-run", "run_command", {"command": "echo hi"}),
        ("tc-st", "git_status", {}),
        ("tc-df", "git_diff", {}),
    ):
        tc = ToolCallItem(id=tool_id, name=tool_name, arguments_json=json.dumps(payload), status="running")
        await agent._execute_single_tool_call(
            session_id=session.id, run_id="r1", assistant_msg=msg, tc=tc
        )

    assert dict(seen_preview)["edit_file"] == expected_ro
    assert dict(seen_preview)["write_file"] == expected_ro
    assert dict(seen_preview)["run_command"] == expected_ro
    exec_map = dict(seen_exec)
    assert exec_map["edit_file"]["read_only_paths"] == expected_ro
    assert exec_map["write_file"]["read_only_paths"] == expected_ro
    assert exec_map["run_command"]["read_only_paths"] == expected_ro
    assert exec_map["run_command"]["git_paths"] == expected_git
    assert exec_map["run_command"]["repos"] == expected_repos
    assert exec_map["git_status"]["repos"] == expected_repos
    assert exec_map["git_diff"]["repos"] == expected_repos


async def test_read_only_recheck_mutation_plan_and_symlink_extra_git_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    api = _make_repo(wrapper / "api")
    vendor = _make_repo(wrapper / "vendor")
    api_rec = _repo_record(ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git"), api)
    vendor_rec = _repo_record(ProjectRepo(id="vendor", name="vendor", rel_path="vendor", path=str(vendor), kind="git", read_only=True), vendor)
    state = {"repos": [api_rec, vendor_rec]}

    session = SessionSummary(
        id="sess-aprv-1",
        title="Approve",
        workspace_path=str(wrapper),
        agent_id="local",
        model_id="m",
        agent_mode="agent",
        auto_approve=False,
        created_at="2026-12-26T00:00:00Z",
        updated_at="2026-12-26T00:00:00Z",
    )
    fake_db = SimpleNamespace(
        get_session=AsyncMock(return_value=session),
        update_message=AsyncMock(),
        create_approval=AsyncMock(),
        cancel_approval=AsyncMock(),
        list_messages=AsyncMock(return_value=[]),
    )
    broadcaster = SessionBroadcaster()
    approvals = ApprovalManager()
    agent = AgentRunner(
        db=fake_db,  # type: ignore[arg-type]
        lmstudio=LMStudioClient("http://127.0.0.1:9"),
        broadcaster=broadcaster,
        approvals=approvals,
        questions=QuestionManager(),
    )
    agent.keeper = SimpleNamespace(
        record_of=lambda _sid: SimpleNamespace(repos=state["repos"], project=str(wrapper)),
        _wait_record_taint_tasks=AsyncMock(),
        tainted_by=lambda _sid: [],
        is_rule_session_async=AsyncMock(return_value=False),
        is_rule_session=lambda _sid: False,
        is_always_allowed=lambda *_: False,
    )  # type: ignore[assignment]

    async def _approve_after_ro(_sid: str, event: dict[str, object]) -> None:
        if event.get("type") == "approval_required":
            approval = event["approval"]
            assert isinstance(approval, dict)
            # Mark api read-only while waiting for approval.
            state["repos"] = [
                _repo_record(ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git", read_only=True), api),
                vendor_rec,
            ]
            approvals.resolve_future(str(approval["id"]), "approve")

    monkeypatch.setattr(broadcaster, "broadcast", _approve_after_ro)
    msg = ChatMessage(
        id="m1", session_id=session.id, role="assistant", content="",
        agent_mode="agent", created_at="2026-12-26T00:00:00Z",
    )
    tc = ToolCallItem(
        id="tc-edit-ro",
        name="edit_file",
        arguments_json=json.dumps({"path": "api/README.md", "old_text": "api", "new_text": "changed"}),
        status="running",
    )
    await agent._execute_single_tool_call(session_id=session.id, run_id="r1", assistant_msg=msg, tc=tc)
    assert tc.status == "rejected"
    assert "read-only" in tc.output.lower()
    assert (api / "README.md").read_text() == "api\n"

    # Direct execute_tool_detailed enforces read_only_paths on mutation_plan commits.
    preview = tools.preview_edit_file(wrapper, "vendor/README.md", "vendor", "hacked")
    assert preview.mutation_plan is not None
    with pytest.raises(tools.WorkspaceSecurityError):
        await tools.execute_tool_detailed(
            wrapper,
            "edit_file",
            {"path": "vendor/README.md", "old_text": "vendor", "new_text": "hacked"},
            mutation_plan=preview.mutation_plan,
            read_only_paths=(str(vendor),),
        )
    assert (vendor / "README.md").read_text() == "vendor\n"

    # Symlinked extra_git_paths directories deny their resolved target subpath.
    real_mods = tmp_path / "real-modules"
    real_mods.mkdir()
    link_mods = wrapper / "modules-link"
    link_mods.symlink_to(real_mods)
    literals, subpaths = tools._collect_git_deny_paths(str(wrapper), extra_git_paths=(str(link_mods),))
    assert str(link_mods) in literals or os.path.realpath(link_mods) in literals
    assert os.path.realpath(real_mods) in subpaths


# ------------------------------------------------------------------ review regressions


async def test_revert_moved_cas_failure_does_not_overwrite_concurrent_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "cas-edit")
    (repo / "mod.txt").write_text("before\n")
    (repo / "del.txt").write_text("gone\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Base")
    before = _git(repo, "rev-parse", "HEAD")

    _git(repo, "switch", "-qc", "topic")
    (repo / "mod.txt").write_text("after\n")
    (repo / "del.txt").unlink()
    (repo / "added.txt").write_text("new\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "Topic")
    topic = _git(repo, "rev-parse", "HEAD")

    _git(repo, "switch", "-q", "main")
    after = await git_merge.join(str(repo), before, topic, "Merge topic")
    await git_merge._move_to(str(repo), after)
    manifest = await git_multi.build_manifest(str(repo), before, after)

    real_ask = git_multi.ask
    expected_mod_index = ""
    expected_del_index = ""

    async def _race_commit(folder: str | Path, *args: str, **kw: object) -> str | None:
        nonlocal expected_mod_index, expected_del_index
        if "update-ref" in args:
            root = Path(folder)
            (root / "mod.txt").write_text("user edit\n")
            (root / "del.txt").write_text("user new\n")
            _git(root, "add", "mod.txt", "del.txt")
            _git(root, "commit", "-qm", "Concurrent edit")
            expected_mod_index = _git(root, "ls-files", "--stage", "mod.txt")
            expected_del_index = _git(root, "ls-files", "--stage", "del.txt")
            return None
        return await real_ask(folder, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(git_multi, "ask", _race_commit)
    with pytest.raises(git_multi.RevertError) as exc_info:
        await git_multi.revert_moved(str(repo), "main", before, after, manifest)

    msg = str(exc_info.value)
    assert "moved" in msg
    assert "Nothing was overwritten" not in msg
    assert (repo / "mod.txt").read_text() == "user edit\n"
    assert (repo / "del.txt").read_text() == "user new\n"
    assert _git(repo, "ls-files", "--stage", "mod.txt") == expected_mod_index
    assert _git(repo, "ls-files", "--stage", "del.txt") == expected_del_index


async def test_why_keep_and_remove_refuse_gitignored_and_tool_folder_nested_repos(tmp_path: Path) -> None:
    wrapper = tmp_path / "harbor"
    wrapper.mkdir()
    api = _make_repo(wrapper / "api")
    (api / ".gitignore").write_text("scratch/\nbuild/\n")
    (api / "package.json").write_text("{}\n")
    _git(api, "add", ".gitignore", "package.json")
    _git(api, "commit", "-qm", "Ignore scratch and build")
    api_entry = ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git", target="main")
    made = await git_multi.make_multi_copy(str(wrapper), "nested-ign", [api_entry])
    api_copy = Path(made.folders["api"])
    records = [_repo_record(api_entry, api_copy)]

    # Gitignored nested repo inside managed worktree blocks removal.
    extra = _make_repo(api_copy / "scratch" / "extra")
    assert "another Git repository" in (await git_multi.why_keep_multi_copy(made.copy_root, records) or "")
    assert await git_multi.remove_multi_copy(made.copy_root, records, has_landed=True) is None
    assert extra.exists()

    # Nested repo inside a TOOL_FOLDERS / _BUILT_FROM directory also blocks removal and _is_made_again.

    remove_folder(api_copy / "scratch")
    build_extra = _make_repo(api_copy / "build" / "extra")
    assert git_work._is_made_again(api_copy / "build") is False
    assert "another Git repository" in (await git_multi.why_keep_multi_copy(made.copy_root, records) or "")
    assert await git_multi.remove_multi_copy(made.copy_root, records, has_landed=True) is None
    assert build_extra.exists()

    # Also catches nested repo when super sits at rel_path == ".".
    remove_folder(api_copy / "build")
    await git_multi.remove_multi_copy(made.copy_root, records, has_landed=True)

    super_repo = _make_repo(tmp_path / "super-dot")
    (super_repo / ".gitignore").write_text("scratch/\n")
    _git(super_repo, "add", ".gitignore")
    _git(super_repo, "commit", "-qm", "Ignore scratch")
    super_entry = ProjectRepo(id="super", name="super", rel_path=".", path=str(super_repo), kind="git", target="main")
    made_dot = await git_multi.make_multi_copy(str(super_repo), "nested-dot", [super_entry])
    dot_copy = Path(made_dot.folders["super"])
    dot_extra = _make_repo(dot_copy / "scratch" / "extra")
    dot_records = [_repo_record(super_entry, dot_copy)]
    assert "another Git repository" in (await git_multi.why_keep_multi_copy(made_dot.copy_root, dot_records) or "")
    assert await git_multi.remove_multi_copy(made_dot.copy_root, dot_records, has_landed=True) is None
    assert dot_extra.exists()


async def test_make_multi_copy_rolls_back_and_preserves_submodule_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapper = tmp_path / "rollback"
    wrapper.mkdir()
    api = _make_repo(wrapper / "api")
    api_entry = ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git", target="main")

    # Failure in copy_setup.run_after_make rolls back created worktree, branch, and copy_root.
    real_run_after = copy_setup.run_after_make

    async def _boom_setup(*args: object, **kwargs: object) -> copy_setup.SetupRun:
        raise RuntimeError("setup exploded")

    monkeypatch.setattr(copy_setup, "run_after_make", _boom_setup)
    with pytest.raises(RuntimeError, match="setup exploded"):
        await git_multi.make_multi_copy(str(wrapper), "rb-setup", [api_entry])
    assert len(_git(api, "worktree", "list").splitlines()) == 1
    assert "hyg/" not in _git(api, "branch")
    assert not git_multi.copy_root_of(str(wrapper), "rb-setup").exists()

    # Cancellation in nets.begin rolls back created worktree, branch, and copy_root.
    monkeypatch.setattr(copy_setup, "run_after_make", real_run_after)
    nets = Nets()

    async def _cancel_begin(*args: object, **kwargs: object) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(nets, "begin", _cancel_begin)
    with pytest.raises(asyncio.CancelledError):
        await git_multi.make_multi_copy(str(wrapper), "rb-net", [api_entry], nets=nets)
    assert len(_git(api, "worktree", "list").splitlines()) == 1
    assert "hyg/" not in _git(api, "branch")
    assert not git_multi.copy_root_of(str(wrapper), "rb-net").exists()

    # Submodule tracking S2 while super gitlink sits at S1 stays on its branch and keeps core.worktree intact.
    sub_remote = _make_bare_repo(tmp_path / "sub-keep.git", branch="main")
    super_repo = _make_repo(tmp_path / "super-keep", branch="main")
    _git(super_repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", "-b", "main", str(sub_remote), "libs/core")
    _git(super_repo, "commit", "-qm", "Add core at S1")
    s1_sha = _git(super_repo / "libs" / "core", "rev-parse", "HEAD")

    sub_mod_dir = super_repo / ".git" / "modules" / "libs" / "core"
    _git(super_repo / "libs" / "core", "switch", "-q", "main")
    (super_repo / "libs" / "core" / "s2.txt").write_text("s2\n")
    _git(super_repo / "libs" / "core", "add", "s2.txt")
    _git(super_repo / "libs" / "core", "commit", "-qm", "S2")
    s2_sha = _git(super_repo / "libs" / "core", "rev-parse", "HEAD")
    assert s2_sha != s1_sha

    out_file = tmp_path / "script-saw.txt"
    cfg_file = super_repo / "t3.json"
    cfg_file.write_text(
        json.dumps(
            {
                "worktreeSubmodules": "top-level",
                "scripts": [
                    {
                        "name": "verify-sub",
                        "runOnWorktreeCreate": True,
                        "command": (
                            f'{{ git -C libs/core symbolic-ref --short HEAD; '
                            f'git -C libs/core rev-parse HEAD; '
                            f'git config --file "{sub_mod_dir / "config"}" --get core.worktree; }} > "{out_file}"'
                        ),
                    }
                ],
            }
        )
    )
    _git(super_repo, "add", "t3.json")
    _git(super_repo, "commit", "-qm", "Add t3 config")
    t3_cfg = project_config.read_t3_config(str(super_repo))
    approved = {"super": {t3_cfg.scripts[0].id: t3_cfg.scripts[0].trust_hash}}

    super_entry = ProjectRepo(id="super", name="super", rel_path=".", path=str(super_repo), kind="git", target="main")
    sub_entry = ProjectRepo(
        id="libs/core", name="core", rel_path="libs/core", path=str(super_repo / "libs" / "core"),
        kind="submodule", target="main", parent_repo_id="super",
    )
    made = await git_multi.make_multi_copy(
        str(super_repo), "sub-keep-1", [super_entry, sub_entry], approved_actions=approved
    )
    try:
        lines = out_file.read_text().splitlines()
        assert lines[0].startswith("hyg/")
        assert lines[1] == s2_sha
        expected_wt = _git(super_repo, "config", "--file", str(sub_mod_dir / "config"), "--get", "core.worktree")
        assert lines[2] == expected_wt
        assert made.setup_runs["super"].state == "ready"
        assert made.setup_runs["libs/core"].state == "ready"
    finally:
        await git_multi.remove_multi_copy(
            made.copy_root,
            [_repo_record(super_entry, made.folders["super"]), _repo_record(sub_entry, made.folders["libs/core"])],
        )

    # If a parent setup script detaches the submodule and leaves a colliding file, setup_runs reports the branch error.
    async def _detach_with_collision(project_root: str, copy_path: str, **kwargs: object) -> copy_setup.SetupRun:
        if os.path.realpath(project_root) == os.path.realpath(super_repo):
            sub_dir = Path(copy_path) / "libs" / "core"
            _git(sub_dir, "switch", "-q", "--detach", s1_sha)
            (sub_dir / "s2.txt").write_text("untracked blocker\n")
        return await real_run_after(project_root, copy_path, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(copy_setup, "run_after_make", _detach_with_collision)
    made_fail = await git_multi.make_multi_copy(str(super_repo), "sub-fail-1", [super_entry, sub_entry])
    assert made_fail.setup_runs["libs/core"].state == "failed"
    assert made_fail.setup_runs["libs/core"].step == "branch"
    assert made_fail.setup_runs["libs/core"].missing


async def test_remove_multi_copy_rechecks_dirtiness_after_ignored_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapper = tmp_path / "dirty-scan"
    wrapper.mkdir()
    api = _make_repo(wrapper / "api")
    (api / ".gitignore").write_text("build/\nnode_modules/\n")
    _git(api, "add", ".gitignore")
    _git(api, "commit", "-qm", "Ignore")
    api_entry = ProjectRepo(id="api", name="api", rel_path="api", path=str(api), kind="git", target="main")
    made = await git_multi.make_multi_copy(str(wrapper), "rechk1", [api_entry])
    api_copy = Path(made.folders["api"])
    copy_root = Path(made.copy_root)
    (api_copy / "build").mkdir()
    (api_copy / "build" / "notes.txt").write_text("unique\n")
    (api_copy / "node_modules" / "pkg").mkdir(parents=True)
    (api_copy / "node_modules" / "pkg" / "index.js").write_text("cached\n")

    real_ignored = git_work._ignored_only_here

    async def _dirty_during_scan(root: str, common: str, **kwargs: object) -> tuple[str | None, list[Path]]:
        result = await real_ignored(root, common, **kwargs)  # type: ignore[arg-type]
        (api_copy / "README.md").write_text("saved mid-scan\n")
        return result

    monkeypatch.setattr(git_work, "_ignored_only_here", _dirty_during_scan)
    records = [_repo_record(api_entry, api_copy)]
    assert await git_multi.remove_multi_copy(str(copy_root), records, has_landed=True) is None
    assert copy_root.exists()
    assert not _trash_of(copy_root).exists()
    assert (api_copy / "build" / "notes.txt").read_text() == "unique\n"
    assert (api_copy / "node_modules" / "pkg" / "index.js").read_text() == "cached\n"
    assert (api_copy / "README.md").read_text() == "saved mid-scan\n"


async def test_run_command_streaming_uses_prepared_watch_without_per_chunk_rescan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapper = tmp_path / "stream-watch"
    wrapper.mkdir()
    folders = [str(repo) for repo in _many_repos(wrapper)]

    session = SessionSummary(
        id="sess-stream-1",
        title="Stream",
        workspace_path=str(wrapper),
        agent_id="local",
        model_id="m",
        agent_mode="auto",
        created_at="2026-12-26T00:00:00Z",
        updated_at="2026-12-26T00:00:00Z",
    )
    fake_db = SimpleNamespace(
        get_session=AsyncMock(return_value=session),
        update_message=AsyncMock(),
        create_approval=AsyncMock(),
        cancel_approval=AsyncMock(),
        list_messages=AsyncMock(return_value=[]),
    )
    broadcaster = SessionBroadcaster()
    events: list[dict[str, object]] = []

    async def _capture(_sid: str, event: dict[str, object]) -> None:
        events.append(event)

    monkeypatch.setattr(broadcaster, "broadcast", _capture)
    agent = AgentRunner(
        db=fake_db,  # type: ignore[arg-type]
        lmstudio=LMStudioClient("http://127.0.0.1:9"),
        broadcaster=broadcaster,
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    agent.keeper = SimpleNamespace(
        record_of=lambda _sid: None,
        _wait_record_taint_tasks=AsyncMock(),
        tainted_by=lambda _sid: [],
        is_rule_session_async=AsyncMock(return_value=False),
        is_rule_session=lambda _sid: False,
        is_always_allowed=lambda *_: False,
    )  # type: ignore[assignment]
    await agent.nets.begin(session.id, str(wrapper), *folders)
    net = agent.nets._of[session.id]

    token_calls = 0
    look_now_calls = 0
    real_tokens = net._secret_tokens
    real_look = net.look

    def _spy_tokens(value: str) -> list[str]:
        nonlocal token_calls
        token_calls += 1
        return real_tokens(value)

    def _spy_look(*, now: bool = False) -> None:
        nonlocal look_now_calls
        if now:
            look_now_calls += 1
        real_look(now=now)

    monkeypatch.setattr(net, "_secret_tokens", _spy_tokens)
    monkeypatch.setattr(net, "look", _spy_look)

    async def _fake_exec(*args: object, on_output_delta: object = None, **kwargs: object) -> tools.ToolExecutionResult:
        env_path = wrapper / "r00" / "new" / ".env"
        env_path.parent.mkdir(parents=True, exist_ok=True)
        env_path.write_text("MID_KEY=StreamedMidSecret88\n")
        assert callable(on_output_delta)
        for chunk in ("line 1\n", "StreamedMid", "Secret88\n", "line 4\n"):
            await on_output_delta(chunk)  # type: ignore[misc]
        return tools.ToolExecutionResult(output="StreamedMidSecret88\n", is_error=False)

    monkeypatch.setattr(agent_module, "execute_tool_detailed", _fake_exec)

    class _DeltaScrubber:
        def __init__(self, values: object) -> None:
            self._stream = Stream(values)  # type: ignore[arg-type]

        def feed(self, piece: str) -> str:
            return self._stream.next(piece)

        def flush(self) -> str:
            return self._stream.rest()

    msg = ChatMessage(
        id="m-stream", session_id=session.id, role="assistant", content="",
        agent_mode="auto", created_at="2026-12-26T00:00:00Z",
    )
    tc = ToolCallItem(
        id="tc-stream",
        name="run_command",
        arguments_json=json.dumps({"command": "cat r00/new/.env"}),
        status="running",
    )
    await agent._execute_single_tool_call(
        session_id=session.id,
        run_id="r1",
        assistant_msg=msg,
        tc=tc,
        scrub_text=lambda text: agent.nets.out_of(session.id, text),
        delta_scrubber_factory=lambda: _DeltaScrubber(net.values),
    )

    assert token_calls == 1
    assert look_now_calls == 1
    deltas = "".join(str(e.get("delta") or "") for e in events if e.get("type") == "tool_output_delta")
    assert "StreamedMidSecret88" not in deltas
    assert "StreamedMidSecret88" not in tc.output


async def test_refresh_comment_nets_scales_timeout_and_scans_all_plus_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrapper = tmp_path / "refresh-many"
    wrapper.mkdir()
    repos = []
    expected_secrets: list[str] = []
    for idx, repo in enumerate(_many_repos(wrapper)):
        sub = repo / "config" / f"s{idx:02d}"
        sub.mkdir(parents=True)
        secret = f"FreshSecretRepo{idx:02d}XYZ"
        (sub / ".env").write_text(f"TOKEN={secret}\n")
        repos.append(_repo_record(ProjectRepo(id=f"r{idx:02d}", name=f"r{idx:02d}", rel_path=f"r{idx:02d}", path=str(repo), kind="git"), repo))
        expected_secrets.append(secret)

    ro = _make_repo(wrapper / "ro")
    (ro / ".env").write_text("RO_TOKEN=OldRoSecret11\n")
    repos.append(_repo_record(ProjectRepo(id="ro", name="ro", rel_path="ro", path=str(ro), kind="git", read_only=True), ro))

    db = Database(tmp_path / "home" / "refresh.db")
    await db.init()
    agent = AgentRunner(
        db=db,
        lmstudio=LMStudioClient("http://127.0.0.1:9"),
        broadcaster=SessionBroadcaster(),
        approvals=ApprovalManager(),
        questions=QuestionManager(),
    )
    agent.keeper = SimpleNamespace(
        record_of=lambda _sid: SimpleNamespace(repos=repos, project=str(wrapper)),
    )  # type: ignore[assignment]
    session = SessionSummary(
        id="sess-refresh-1",
        title="Refresh",
        workspace_path=str(wrapper),
        agent_id="local",
        model_id="m",
        created_at="2026-12-26T00:00:00Z",
        updated_at="2026-12-26T00:00:00Z",
    )
    await agent.nets.begin(
        session.id,
        str(wrapper),
        *(r.path for r in repos if not r.read_only),
        read_only_folders=[str(ro)],
    )
    # Rotate secrets after begin so refresh must re-read disk for all 45 repos and read_only repo.
    for idx, secret in enumerate(expected_secrets):
        (wrapper / f"r{idx:02d}" / "config" / f"s{idx:02d}" / ".env").write_text(f"TOKEN=Rotated{secret}\n")
    (ro / ".env").write_text("RO_TOKEN=RotatedRoSecret99\n")

    seen_timeouts: list[float | None] = []
    real_timeout = asyncio.timeout

    def _spy_timeout(delay: float | None) -> object:
        seen_timeouts.append(delay)
        return real_timeout(delay)

    ro_real = os.path.realpath(ro)
    ro_git_cwds: list[str] = []
    real_git_run = git_run.run

    async def _spy_git_run(argv: list[str], cwd: object, *args: object, **kw: object) -> tuple[int, str, str]:
        resolved = os.path.realpath(str(cwd))
        if resolved == ro_real or Path(resolved).is_relative_to(Path(ro_real)):
            ro_git_cwds.append(resolved)
        return await real_git_run(argv, cwd, *args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(asyncio, "timeout", _spy_timeout)
    monkeypatch.setattr(git_run, "run", _spy_git_run)
    monkeypatch.setattr(where_module, "run", _spy_git_run)

    values = await agent._refresh_comment_nets(session, skip_begin=True)
    assert values is not None
    assert ro_git_cwds == []
    assert seen_timeouts and all(delay is not None and delay > agent_module.MAX_SNAPSHOT_SECONDS for delay in seen_timeouts)
    for secret in expected_secrets:
        assert f"Rotated{secret}" not in values.out_of(f"leak Rotated{secret}")
    assert "RotatedRoSecret99" not in values.out_of("leak RotatedRoSecret99")


async def test_take_snapshot_retries_when_file_ignored_mid_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _make_repo(tmp_path / "snap-race")
    (repo / ".env").write_text("SECRET=RaceSecret77\n")
    real_left_out = git_work._left_out
    wrote_exclude = False

    async def _racing_left_out(folder: str) -> list[str]:
        nonlocal wrote_exclude
        found = await real_left_out(folder)
        if not wrote_exclude:
            wrote_exclude = True
            exclude = repo / ".git" / "info" / "exclude"
            exclude.parent.mkdir(parents=True, exist_ok=True)
            exclude.write_text("/.env\n")
        return found

    monkeypatch.setattr(git_work, "_left_out", _racing_left_out)
    kept = await git_work.take_snapshot(str(repo), "s-race", "m1")
    assert kept is not None
    assert _git(repo, "rev-parse", "--verify", "refs/hypergravity/s-race/m1") == kept
    assert ".env" not in _git(repo, "ls-tree", "-r", "--name-only", kept)


async def test_remove_multi_copy_checks_every_index_before_removing_the_first_folder(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repos = [
        ProjectRepo(id=name, name=name, rel_path=name, path=str(_make_repo(workspace / name)), kind="git", target="main")
        for name in ("api", "web")
    ]
    made = await git_multi.make_multi_copy(str(workspace), "hidden", repos)
    records = [_repo_record(repo, made.folders[repo.id]) for repo in repos]
    web = Path(made.folders["web"])
    _git(web, "update-index", "--assume-unchanged", "README.md")
    (web / "README.md").write_text("local edits\n")
    assert await git_multi.remove_multi_copy(made.copy_root, records, has_landed=True) is None
    assert Path(made.folders["api"]).is_dir()
    assert (web / "README.md").read_text() == "local edits\n"


def _restore_pair(tmp_path: Path) -> tuple[Path, Path, list[SimpleNamespace]]:
    api, app = (_make_repo(tmp_path / name) for name in ("api", "app"))
    repos = [
        _repo_record(ProjectRepo(id=p.name, name=p.name, rel_path=p.name, path=str(p), kind="git"), p)
        for p in (api, app)
    ]
    return api, app, repos


async def test_retry_of_partial_undo_keeps_the_note_already_recovered(tmp_path: Path) -> None:
    api, app, repos = _restore_pair(tmp_path)
    await git_multi.take_multi_snapshot(repos, "s", "start")
    for p in (api, app):
        (p / "note").write_text(p.name)
    await git_multi.go_back_multi(repos, "s", "start")
    assert not any((p / "note").exists() for p in (api, app))

    (app / ".gitignore").write_text("note\n")
    (app / "note").write_text("local")
    blocked = await git_multi.go_back_multi(repos, "s", "undo")
    assert [r.name for r in blocked.repos if r.error] == ["app"]
    assert (api / "note").read_text() == "api" and (app / "note").read_text() == "local"

    (app / "note").rename(tmp_path / "local")
    retry = await git_multi.go_back_multi(repos, "s", "undo")
    assert [f.path for f in retry.files] == ["app/note"]
    assert (api / "note").read_text() == "api" and (app / "note").read_text() == "app"
    assert (app / ".gitignore").read_text() == "note\n"
    again = await git_multi.go_back_multi(repos, "s", "undo")
    assert not again.files and all(r.error is None for r in again.repos)


async def test_undo_leaves_a_repository_that_restore_never_changed_alone(tmp_path: Path) -> None:
    api, app, repos = _restore_pair(tmp_path)
    await git_multi.take_multi_snapshot(repos, "s", "start")
    (api / "note").write_text("keep")
    await git_multi.go_back_multi(repos, "s", "start")
    (app / "README.md").write_text("edited later")
    await git_multi.go_back_multi(repos, "s", "undo")
    assert (api / "note").read_text() == "keep"
    assert (app / "README.md").read_text() == "edited later"


async def test_retry_of_partial_restore_keeps_the_first_copy_in_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, app, repos = _restore_pair(tmp_path)
    await git_multi.take_multi_snapshot(repos, "s", "start")
    for p in (api, app):
        (p / "note").write_text(p.name)
    apply = git_work._apply_restore

    async def full_disk(folder: str, found: git_work.Restore, then: str) -> None:
        if folder == str(app):
            raise OSError("disk full")
        await apply(folder, found, then)

    with monkeypatch.context() as patch:
        patch.setattr(git_work, "_apply_restore", full_disk)
        partial = await git_multi.go_back_multi(repos, "s", "start")
    assert [r.name for r in partial.repos if r.error] == ["app"]
    assert not (api / "note").exists() and (app / "note").read_text() == "app"

    (api / "later").write_text("by hand")
    preview = await git_multi.look_back_multi(repos, "s", "start")
    assert [f.path for f in preview.files] == ["app/note"]
    retry = await git_multi.go_back_multi(repos, "s", "start")
    assert (api / "later").read_text() == "by hand"
    assert [f.path for f in retry.files] == ["app/note"]
    undone = await git_multi.go_back_multi(repos, "s", "undo")
    assert {f.path for f in undone.files} == {"api/note", "app/note"}
    assert (api / "note").read_text() == "api" and (app / "note").read_text() == "app"
    assert (api / "later").read_text() == "by hand"


async def test_a_new_restore_to_the_same_message_gets_its_own_undo(tmp_path: Path) -> None:
    api, app, repos = _restore_pair(tmp_path)
    await git_multi.take_multi_snapshot(repos, "s", "start")
    (api / "first").write_text("first")
    assert not any(r.error for r in (await git_multi.go_back_multi(repos, "s", "start")).repos)
    (app / "second").write_text("second")
    assert not any(r.error for r in (await git_multi.go_back_multi(repos, "s", "start")).repos)
    undone = await git_multi.go_back_multi(repos, "s", "undo")
    assert [f.path for f in undone.files] == ["app/second"]
    assert not (api / "first").exists() and (app / "second").read_text() == "second"


@pytest.mark.parametrize("interrupted", [False, True])
async def test_refused_group_restore_keeps_the_last_real_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interrupted: bool
) -> None:
    api, app, repos = _restore_pair(tmp_path)
    await git_multi.take_multi_snapshot(repos, "s", "start")
    blocked = app / "draft"
    blocked.write_text("in snapshot")
    await git_multi.take_multi_snapshot(repos, "s", "next")
    blocked.unlink()

    note = api / "saved"
    note.write_text("only in undo")
    restored = await git_multi.go_back_multi(repos, "s", "start")
    assert [item.path for item in restored.files] == ["api/saved"] and not note.exists()
    (app / ".git/info/exclude").write_text("draft\n")
    blocked.write_text("my draft")

    async def stop(folder: str, found: git_work.Restore, then: str) -> None:
        raise asyncio.CancelledError

    if interrupted:
        with monkeypatch.context() as patch:
            patch.setattr(git_work, "_apply_restore", stop)
            with pytest.raises(asyncio.CancelledError):
                await git_multi.go_back_multi(repos, "s", "next")
    else:
        refused = await git_multi.go_back_multi(repos, "s", "next")
        assert [row.name for row in refused.repos if row.error] == ["app"]
        assert not refused.files and blocked.read_text() == "my draft"

    preview = await git_multi.look_back_multi(repos, "s", "undo")
    assert [r.path for r in preview.files] == ["api/saved"]
    assert (await git_multi.go_back_multi(repos, "s", "undo")).files == preview.files
    assert blocked.read_text() == "my draft"
    assert note.read_text() == "only in undo"


async def test_drive_removed_during_group_restore_can_return_for_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, app, repos = _restore_pair(tmp_path)
    await git_multi.take_multi_snapshot(repos, "s", "start")
    for p in (api, app):
        (p / "note").write_text(p.name)
    detached = tmp_path / "detached"
    apply = git_work._apply_restore

    async def detach(folder: str, found: git_work.Restore, then: str) -> None:
        await apply(folder, found, then)
        if folder == str(api):
            app.rename(detached)

    with monkeypatch.context() as patch:
        patch.setattr(git_work, "_apply_restore", detach)
        partial = await git_multi.go_back_multi(repos, "s", "start")
    assert [r.name for r in partial.repos if r.error] == ["app"]
    assert [r.path for r in partial.files] == ["api/note"]
    assert not (api / "note").exists() and (detached / "note").read_text() == "app"
    detached.rename(app)
    (app / "note").write_text("by hand")
    preview = await git_multi.look_back_multi(repos, "s", "undo")
    assert [r.path for r in preview.files] == ["api/note"]
    assert (await git_multi.go_back_multi(repos, "s", "undo")).files == preview.files
    assert (api / "note").read_text() == "api" and (app / "note").read_text() == "by hand"
