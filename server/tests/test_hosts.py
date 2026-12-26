"""Tests for GitHub, GitLab, and Forgejo host adapters and shared helpers."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server import git_run, git_work
from hypergravity_server.hosts import (
    ForgejoHost,
    GitHubHost,
    GitLabHost,
    HostAuthError,
    HostConflict,
    HostNotSupported,
    HostProblem,
    host_for_folder,
    host_status,
)
from hypergravity_server.hosts.base import (
    clean_host_text,
    clean_log_tail,
    clean_url,
    parse_auth_accounts,
    slice_page,
)


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    settings = tmp_path / "gitconfig"
    settings.write_text("[user]\nname = Test\nemail = test@localhost\n[init]\ndefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    folder = tmp_path / "repo"
    folder.mkdir()
    _git(folder, "init", "-q")
    (folder / "a.txt").write_text("hello\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "First")
    _git(folder, "remote", "add", "origin", "https://github.com/me/plums.git")
    return folder.resolve()


class FakeCLI:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], str | None]] = []
        self.handler: Any = lambda argv, given: (0, "{}", "")

    async def run(
        self,
        argv: list[str],
        _folder: str | Path,
        *,
        limit: float = 30,
        given: str | None = None,
        env: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        self.calls.append((list(argv), given))
        return self.handler(argv, given)


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> FakeCLI:
    fake = FakeCLI()
    monkeypatch.setattr(git_run, "run", fake.run)

    async def path() -> str:
        return "/fake/bin"

    monkeypatch.setattr(git_work, "search_path", path)
    monkeypatch.setattr("hypergravity_server.hosts.base.find_program", lambda name, _p: f"/fake/bin/{name}")
    monkeypatch.setattr("hypergravity_server.hosts.cli_installed", _always_true)
    return fake


async def _always_true(_cli: str) -> bool:
    return True


def _gh_pr(head_sha: str = "sha111", **more: Any) -> dict[str, Any]:
    return {
        "number": 214,
        "url": "https://github.com/me/plums/pull/214",
        "title": "Add rate limits \x1b[31mnow\x1b[0m",
        "body": "Body token=sk-1234567890abcdef123456",
        "state": "OPEN",
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "reviewDecision": "CHANGES_REQUESTED",
        "headRefName": "hyg/rate",
        "baseRefName": "main",
        "headRefOid": head_sha,
        "author": {"login": "alice"},
        "autoMergeRequest": {"enabledAt": "2026-12-25T10:00:00Z"},
        "reviewRequests": [{"login": "sam"}],
        "reviews": [{"author": {"login": "lee"}}],
        "statusCheckRollup": [
            {
                "workflowName": "CI",
                "name": "pytest",
                "conclusion": "FAILURE",
                "startedAt": "2026-12-25T10:05:00Z",
                "detailsUrl": "https://github.com/me/plums/actions/runs/555/job/1",
            },
            {
                "workflowName": "CI",
                "name": "pytest",
                "conclusion": "SUCCESS",
                "startedAt": "2026-12-25T10:00:00Z",
            },
        ],
        **more,
    }


def test_base_helpers() -> None:
    cleaned = clean_host_text("\x1b[31mErr\x1b[0m\ntoken=ghp_1234567890abcdef1234567890abcdef1234")
    assert "\x1b" not in cleaned and "\n" in cleaned and "ghp_" not in cleaned
    long_log = "prefix_sk_1234567890abcdef\n" + ("ok line\n" * 400) + "FINAL FAILURE"
    tail = clean_log_tail(long_log, limit=200)
    assert "FINAL FAILURE" in tail and "prefix_sk" not in tail
    assert clean_url("https://github.com/me/plums/pull/1") == "https://github.com/me/plums/pull/1"
    assert clean_url("javascript:alert(1)") == ""
    assert parse_auth_accounts("Logged in to github.com account alice\nLogged in to github.com account bob (active)") == (
        True, "bob", ["alice", "bob"],
    )
    assert slice_page([1, 2, 3, 4], page=2, page_size=2) == ([3, 4], False)
    assert slice_page([1], page=2, page_size=2) == ([], False)
    assert slice_page([1, 2], page=1, page_size=2, offset_applied=True) == ([1, 2], False)


async def test_github_reads_checks_threads_logs_and_scrubs(repo: Path, cli: FakeCLI) -> None:
    host = GitHubHost()

    def handler(argv: list[str], _given: str | None) -> tuple[int, str, str]:
        if argv[0] == "git":
            res = subprocess.run(argv, cwd=repo, capture_output=True, text=True)
            return res.returncode, res.stdout, res.stderr
        if argv[:3] == ["gh", "auth", "status"]:
            return 0, "Logged in to github.com account alice (active)\nLogged in to github.com account orgbot\n", ""
        if argv[:3] == ["gh", "pr", "view"]:
            return 0, json.dumps(_gh_pr()), ""
        if argv[:3] == ["gh", "api", "graphql"]:
            return 0, json.dumps({
                "data": {
                    "repository": {
                        "pullRequest": {
                            "reviewThreads": {
                                "nodes": [
                                    {
                                        "id": "PRRT_1",
                                        "isResolved": False,
                                        "isOutdated": False,
                                        "path": "router.ts",
                                        "line": 42,
                                        "comments": {"nodes": [{"databaseId": 7, "author": {"login": "sam"}, "body": "Handle missing IP", "createdAt": "2026-12-25T10:10:00Z"}]},
                                    },
                                    {
                                        "id": "PRRT_2",
                                        "isResolved": True,
                                        "isOutdated": True,
                                        "path": "router.ts",
                                        "line": 10,
                                        "comments": {"nodes": [{"databaseId": 8, "author": {"login": "lee"}, "body": "Done"}]},
                                    },
                                ]
                            }
                        }
                    }
                }
            }), ""
        if argv[:3] == ["gh", "run", "view"]:
            return 0, "\x1b[31mAssertionError\x1b[0m API_KEY=sk-1234567890abcdef123456", ""
        return 0, "{}", ""

    cli.handler = handler

    status = await host.status(str(repo))
    assert (status.signed_in, status.account, status.accounts) == (True, "alice", ["alice", "orgbot"])

    # include_threads=False avoids graphql call.
    brief = await host.view_request(str(repo), "hyg/rate", include_threads=False)
    assert brief is not None and brief.failed == 1 and brief.checks[0].run_id == "555"
    assert not any(call[0][:3] == ["gh", "api", "graphql"] for call in cli.calls)

    detail = await host.view_request(str(repo), 214, include_threads=True)
    assert detail is not None
    assert detail.title == "Add rate limits now"
    assert "sk-" not in detail.body
    assert detail.auto_merge is True
    assert detail.reviewers == ["sam", "lee"]
    assert detail.unresolved_comments == 1
    assert detail.threads[0].id == "PRRT_1" and detail.threads[0].comment_id == "7" and detail.threads[0].line == 42

    logs = await host.check_logs(str(repo), detail)
    assert "AssertionError" in logs and "sk-" not in logs and "\x1b" not in logs

    # Rejected URLs become "" instead of passing through uncleaned.
    from hypergravity_server.hosts.github import read_pull_request

    bad_url = read_pull_request(_gh_pr(url="javascript:alert(1)"))
    assert bad_url is not None and bad_url.url == ""


async def test_github_mutations_head_checks_secrets_and_issues(repo: Path, cli: FakeCLI) -> None:
    host = GitHubHost()
    current_sha = "sha111"

    def handler(argv: list[str], given: str | None) -> tuple[int, str, str]:
        if argv[0] == "git":
            if "push" in argv:
                return 0, "", ""
            res = subprocess.run(argv, cwd=repo, capture_output=True, text=True)
            return res.returncode, res.stdout, res.stderr
        if argv[:3] == ["gh", "pr", "view"]:
            return 0, json.dumps(_gh_pr(head_sha=current_sha)), ""
        if argv[:3] == ["gh", "pr", "list"]:
            items = [_gh_pr(number=n, url=f"https://github.com/me/plums/pull/{n}") for n in (1, 2, 3)]
            return 0, json.dumps(items), ""
        if argv[:3] == ["gh", "issue", "list"]:
            return 0, json.dumps([{"number": 88, "title": "Dates", "state": "OPEN", "labels": [{"name": "bug"}], "url": "https://github.com/me/plums/issues/88", "body": "Before 1970"}]), ""
        if argv[:3] == ["gh", "issue", "create"]:
            return 0, "https://github.com/me/plums/issues/89\n", ""
        if argv[:3] == ["gh", "issue", "view"]:
            return 0, json.dumps({"number": int(argv[3]), "title": "Dates", "state": "OPEN", "labels": [{"name": "bug"}], "url": f"https://github.com/me/plums/issues/{argv[3]}", "body": "Before 1970"}), ""
        return 0, "https://github.com/me/plums\n", ""

    cli.handler = handler

    # Stale head_sha raises HostConflict before mutating.
    with pytest.raises(HostConflict):
        await host.merge_request(str(repo), 214, head_sha="stale")
    assert not any(call[0][:3] == ["gh", "pr", "merge"] for call in cli.calls)

    # Secret in reply or issue blocks before calling gh.
    cli.calls.clear()
    with pytest.raises(HostProblem, match="may contain secrets"):
        await host.reply_to_thread(str(repo), 214, "PRRT_1", "TOKEN=ghp_1234567890abcdef1234567890abcdef1234")
    with pytest.raises(HostProblem, match="may contain secrets"):
        await host.create_issue(str(repo), "Fix token=sk-1234567890abcdef123456")
    assert cli.calls == []

    # List pagination.
    page = await host.list_requests(str(repo), view="review", page=2, page_size=2)
    assert [r.number for r in page.requests] == [3] and page.has_more is False
    assert any("--search=review-requested:@me" in call[0] for call in cli.calls)

    # Mutations.
    await host.merge_request(str(repo), 214, head_sha="sha111", squash=True)
    await host.set_ready(str(repo), 214, head_sha="sha111")
    await host.close_request(str(repo), 214, head_sha="sha111")
    await host.reopen_request(str(repo), 214, head_sha="sha111")
    await host.set_auto_merge(str(repo), 214, True, head_sha="sha111")
    await host.set_auto_merge(str(repo), 214, False, head_sha="sha111")
    await host.reply_to_thread(str(repo), 214, "PRRT_1", "Fixed", head_sha="sha111")
    await host.reply_to_thread(str(repo), 214, "7", "Done", head_sha="sha111")
    await host.set_reviewers(str(repo), 214, ["@sam"], head_sha="sha111")
    await host.update_base(str(repo), 214, "main", head_sha="sha111")
    cmds = [call[0] for call in cli.calls]
    assert any(c[:5] == ["gh", "pr", "merge", "214", "--squash"] and "--match-head-commit=sha111" in c for c in cmds)
    assert any(c[:4] == ["gh", "pr", "ready", "214"] for c in cmds)
    assert any(c[:4] == ["gh", "pr", "close", "214"] for c in cmds)
    assert any(c[:4] == ["gh", "pr", "reopen", "214"] for c in cmds)
    assert any("--auto" in c for c in cmds) and any("--disable-auto" in c for c in cmds)
    assert any("repos/me/plums/pulls/214/comments/7/replies" in c for c in cmds)
    assert any("--add-reviewer=sam" in c for c in cmds)
    assert any("--base=main" in c for c in cmds)

    # Issues.
    issues = await host.list_issues(str(repo), query="1970")
    assert [i.number for i in issues.issues] == [88]
    created = await host.create_issue(str(repo), "New", "Body", labels=["bug"])
    assert created.number == 89
    await host.update_issue(str(repo), 88, state="closed", labels=["fixed"])
    assert any("--add-label=fixed" in c and "--remove-label=bug" in c for c in [call[0] for call in cli.calls])
    assert any(c[:4] == ["gh", "issue", "close", "88"] for c in [call[0] for call in cli.calls])

    # Publish keeps owner separate from CLI login account and pushes via git_work.push (not --push).
    published = await host.publish_repo(str(repo), "plums", visibility="private", owner="me")
    assert published.name == "me/plums" and published.host == "github"
    create_calls = [c[0] for c in cli.calls if c[0][:3] == ["gh", "repo", "create"]]
    assert create_calls and "--push" not in create_calls[-1]
    assert any(c[0][:2] == ["git", "push"] or (c[0][:1] == ["git"] and "push" in c[0]) for c in cli.calls)

    # Bad args rejected.
    with pytest.raises(HostProblem):
        await host.update_base(str(repo), 214, "--help")
    with pytest.raises(HostProblem):
        await host.publish_repo(str(repo), "../escape")


async def test_github_and_gitlab_verify_account_and_publish_checks_hooks(repo: Path, cli: FakeCLI) -> None:
    gh = GitHubHost()
    gl = GitLabHost()

    def handler(argv: list[str], _given: str | None) -> tuple[int, str, str]:
        if argv[0] == "git":
            res = subprocess.run(argv, cwd=repo, capture_output=True, text=True)
            return res.returncode, res.stdout, res.stderr
        if argv[:3] == ["gh", "auth", "status"]:
            return 0, "Logged in to github.com account personal (active)\nLogged in to github.com account work-bot\n", ""
        if argv[:3] == ["glab", "auth", "status"]:
            return 0, "Logged in to gitlab.com as personal\n", ""
        return 0, "{}", ""

    cli.handler = handler

    gh_status_present = await gh.status(str(repo), account="work-bot")
    assert gh_status_present.signed_in is True and gh_status_present.account == "work-bot"
    gh_status_missing = await gh.status(str(repo), account="other")
    assert gh_status_missing.signed_in is False and gh_status_missing.account is None
    for call in (
        gh.view_request(str(repo), 214, account="work-bot"),
        gh.list_requests(str(repo), account="work-bot"),
        gh.merge_request(str(repo), 214, head_sha="sha111", account="work-bot"),
        gh.create_issue(str(repo), "Bug", account="work-bot"),
        gh.publish_repo(str(repo), "plums", account="work-bot"),
    ):
        with pytest.raises(HostAuthError):
            await call
    assert not any(c[0][:2] in (["gh", "pr"], ["gh", "issue"], ["gh", "repo"]) for c in cli.calls)

    gl_status_missing = await gl.status(str(repo), account="work-bot")
    assert gl_status_missing.signed_in is False and gl_status_missing.account is None
    with pytest.raises(HostAuthError):
        await gl.list_requests(str(repo), account="work-bot")

    # Unapproved pre-push hook blocks GitHub publish_repo before `gh repo create` runs.
    hooks = repo / ".githooks"
    hooks.mkdir()
    hook = hooks / "pre-push"
    hook.write_text("#!/bin/sh\necho ran\n")
    hook.chmod(0o755)
    _git(repo, "config", "core.hooksPath", ".githooks")
    cli.calls.clear()
    with pytest.raises(git_work.HookApprovalNeeded):
        await gh.publish_repo(str(repo), "plums", owner="me", account="personal")
    assert not any(c[0][:3] == ["gh", "repo", "create"] for c in cli.calls)


async def test_gitlab_reads_and_mutates(repo: Path, cli: FakeCLI) -> None:
    _git(repo, "remote", "set-url", "origin", "https://gitlab.com/team/plums.git")
    host = GitLabHost()
    mr = {
        "iid": 12,
        "web_url": "https://gitlab.com/team/plums/-/merge_requests/12",
        "title": "GitLab MR",
        "description": "MR body",
        "state": "opened",
        "draft": True,
        "source_branch": "feat/gl",
        "target_branch": "main",
        "sha": "glsha",
        "author": {"username": "alice"},
        "reviewers": [{"username": "sam"}],
        "detailed_merge_status": "requested_changes",
        "merge_when_pipeline_succeeds": True,
        "head_pipeline": {"id": 77, "status": "failed"},
    }

    def handler(argv: list[str], _given: str | None) -> tuple[int, str, str]:
        if argv[0] == "git":
            res = subprocess.run(argv, cwd=repo, capture_output=True, text=True)
            return res.returncode, res.stdout, res.stderr
        if argv[:3] == ["glab", "auth", "status"]:
            return 0, "Logged in to gitlab.com as alice\n", ""
        if argv[:3] == ["glab", "mr", "view"]:
            return 0, json.dumps(mr), ""
        if argv[:2] == ["glab", "api"] and "pipelines/77/jobs" in argv[2]:
            return 0, json.dumps([{"id": 101, "name": "test", "stage": "test", "status": "failed"}]), ""
        if argv[:2] == ["glab", "api"] and "discussions" in argv[2]:
            return 0, json.dumps([
                {
                    "id": "disc-1",
                    "notes": [{
                        "id": 5, "resolvable": True, "resolved": False, "system": False,
                        "author": {"username": "sam"}, "body": "Fix nil",
                        "position": {"new_path": "app.py", "new_line": 9},
                    }],
                },
                {
                    "id": "disc-sys",
                    "notes": [{"id": 6, "resolvable": False, "system": True, "body": "assigned"}],
                },
            ]), ""
        if argv[:2] == ["glab", "api"] and "jobs/101/trace" in argv[2]:
            return 0, "boom token=sk-1234567890abcdef123456", ""
        if argv[:3] == ["glab", "mr", "list"]:
            return 0, json.dumps([mr]), ""
        if argv[:3] == ["glab", "issue", "list"]:
            return 0, json.dumps([{"iid": 4, "title": "Issue 4", "state": "opened", "labels": ["bug"], "web_url": "https://gitlab.com/team/plums/-/issues/4", "description": "desc"}]), ""
        if argv[:3] == ["glab", "issue", "create"]:
            return 0, "https://gitlab.com/team/plums/-/issues/5\n", ""
        if argv[:3] == ["glab", "issue", "view"]:
            return 0, json.dumps({"iid": int(argv[3]), "title": "Issue", "state": "opened", "labels": ["bug"], "web_url": "https://gitlab.com/team/plums/-/issues/5"}), ""
        return 0, "https://gitlab.com/team/plums\n", ""

    cli.handler = handler

    status = await host.status(str(repo))
    assert (status.signed_in, status.account) == (True, "alice")

    detail = await host.view_request(str(repo), 12, include_threads=True)
    assert detail is not None and detail.host == "gitlab"
    assert detail.failed == 1 and detail.checks[0].run_id == "101"
    assert detail.unresolved_comments == 1 and detail.threads[0].id == "disc-1"
    assert detail.auto_merge is True and detail.waits_for == "changes"

    logs = await host.check_logs(str(repo), detail)
    assert "boom" in logs and "sk-" not in logs

    await host.merge_request(str(repo), 12, head_sha="glsha", squash=True)
    await host.set_ready(str(repo), 12, head_sha="glsha")
    await host.set_auto_merge(str(repo), 12, False, head_sha="glsha")
    await host.reply_to_thread(str(repo), 12, "disc-1", "Updated", head_sha="glsha")
    await host.set_reviewers(str(repo), 12, ["sam"], head_sha="glsha")
    await host.update_base(str(repo), 12, "develop", head_sha="glsha")
    await host.create_issue(str(repo), "Bug", "Details", labels=["bug"])
    await host.update_issue(str(repo), 4, state="closed", labels=["done"])
    cmds = [call[0] for call in cli.calls]
    assert any("--squash" in c and "--sha=glsha" in c for c in cmds)
    assert any("--ready" in c for c in cmds)
    assert any("cancel_merge_when_pipeline_succeeds" in arg for c in cmds for arg in c)
    assert any("--target-branch=develop" in c for c in cmds)
    assert any(c[:4] == ["glab", "issue", "close", "4"] for c in cmds)


async def test_forgejo_reads_mutates_and_rejects_auto_merge(repo: Path, cli: FakeCLI) -> None:
    _git(repo, "remote", "set-url", "origin", "https://codeberg.org/me/plums.git")
    host = ForgejoHost()
    pr = {
        "index": 7,
        "html_url": "https://codeberg.org/me/plums/pulls/7",
        "title": "WIP: Forgejo PR",
        "body": "Body",
        "state": "open",
        "mergeable": True,
        "head": {"ref": "feat/fj", "sha": "fjsha"},
        "base": {"ref": "main"},
        "user": {"login": "alice"},
        "requested_reviewers": [{"login": "sam"}],
        "statuses": [{"context": "build", "state": "failure", "description": "exit 1"}],
    }
    pr_review = {
        "index": 8,
        "html_url": "https://codeberg.org/me/plums/pulls/8",
        "title": "Review me",
        "body": "Needs look",
        "state": "open",
        "mergeable": True,
        "head": {"ref": "feat/rev", "sha": "revsha"},
        "base": {"ref": "main"},
        "user": {"login": "bob"},
        "requested_reviewers": [{"login": "alice"}],
    }
    pr_closed_same_branch = {
        "index": 2,
        "html_url": "https://codeberg.org/me/plums/pulls/2",
        "title": "Old closed PR",
        "state": "closed",
        "head": {"ref": "feat/fj", "sha": "oldsha"},
        "base": {"ref": "main"},
        "user": {"login": "alice"},
    }
    bool_draft = {
        "index": 9,
        "html_url": "https://codeberg.org/me/plums/pulls/9",
        "title": "Add cache",
        "state": "open",
        "draft": True,
        "head": {"ref": "feat/cache", "sha": "cachesha"},
        "base": {"ref": "main"},
        "user": {"login": "alice"},
    }
    pr_other = {
        "index": 10,
        "html_url": "https://codeberg.org/me/plums/pulls/10",
        "title": "Other PR",
        "state": "open",
        "head": {"ref": "feat/other", "sha": "othersha"},
        "base": {"ref": "main"},
        "user": {"login": "bob"},
    }
    login_rows = [{"name": "codeberg", "user": "alice", "active": True, "token": "never-expose"}]
    merge_conflict = ""

    def handler(argv: list[str], given: str | None) -> tuple[int, str, str]:
        if argv[0] == "git":
            if "push" in argv:
                return 0, "", ""
            res = subprocess.run(argv, cwd=repo, capture_output=True, text=True)
            return res.returncode, res.stdout, res.stderr
        if argv[:3] == ["tea", "login", "list"]:
            return 0, json.dumps(login_rows), ""
        if argv[:3] == ["tea", "pulls", "7"]:
            return 0, json.dumps(pr), ""
        if argv[:3] == ["tea", "pulls", "9"]:
            return 0, json.dumps(bool_draft), ""
        if argv[:3] == ["tea", "pulls", "list"]:
            state = argv[argv.index("--state") + 1] if "--state" in argv else "open"
            page = next((int(a.split("=", 1)[1]) for a in argv if a.startswith("--page=")), 1)
            if state == "closed":
                return 0, json.dumps([pr_closed_same_branch]), ""
            if page == 1:
                return 0, json.dumps([bool_draft] * 30 if "--limit=30" in argv else [bool_draft, pr_other]), ""
            if page == 2:
                return 0, json.dumps([pr, pr_review]), ""
            return 0, json.dumps([]), ""
        if argv[:2] == ["tea", "api"] and argv[2] == "-X" and argv[3] == "POST" and argv[4].endswith("/merge"):
            if merge_conflict:
                return 1, "", merge_conflict
            assert given is not None and json.loads(given) == {"Do": "squash", "head_commit_id": "fjsha"}
            return 0, "{}", ""
        if argv[:2] == ["tea", "api"] and argv[2] == "-X" and argv[3] == "PATCH" and argv[4].endswith("/pulls/9"):
            return 0, json.dumps({**bool_draft, "draft": True}), ""
        if argv[:2] == ["tea", "api"] and "comments" in argv[2]:
            return 0, json.dumps([{"id": 31, "user": {"login": "sam"}, "body": "Nit", "resolved": False}]), ""
        if argv[:3] == ["tea", "issues", "list"]:
            page = next((int(a.split("=", 1)[1]) for a in argv if a.startswith("--page=")), 1)
            if page == 1:
                filler = [{"index": 100 + n, "title": "Other", "state": "open", "body": "plain"} for n in range(30)]
                return 0, json.dumps(filler), ""
            if page == 2:
                return 0, json.dumps([
                    {"index": 1, "title": "Dates", "state": "open", "labels": [{"name": "bug"}], "body": ("x" * 320) + " needle"},
                ]), ""
            return 0, json.dumps([]), ""
        if argv[:3] == ["tea", "issues", "create"]:
            return 0, "https://codeberg.org/me/plums/issues/3\n", ""
        if argv[:3] == ["tea", "issues", "3"]:
            return 0, json.dumps({"index": 3, "title": "New", "state": "open", "labels": []}), ""
        if argv[:3] == ["tea", "issues", "1"]:
            return 0, json.dumps({"index": 1, "title": "Dates", "state": "closed", "labels": ["done"]}), ""
        if argv[:3] == ["tea", "repos", "create"]:
            return 0, "https://codeberg.org/alice/plums\n", ""
        return 0, "https://codeberg.org/me/plums\n", ""

    cli.handler = handler

    status = await host.status(str(repo))
    assert status.signed_in is True and status.account == "codeberg" and status.username == "alice"
    assert "never-expose" not in status.model_dump_json()

    # Open PR on page 2 wins over closed PR on page 1 for the same branch.
    detail = await host.view_request(str(repo), "feat/fj", include_threads=True)
    assert detail is not None and detail.number == 7 and detail.is_draft is True and detail.failed == 1
    assert detail.unresolved_comments == 1 and detail.threads[0].body == "Nit"

    # Mine/review filter against Forgejo username across pages (not login profile name "codeberg").
    mine = await host.list_requests(str(repo), view="mine", page=1, page_size=2)
    assert [r.number for r in mine.requests] == [9, 7]
    review = await host.list_requests(str(repo), view="review", page=1, page_size=2)
    assert [r.number for r in review.requests] == [8]

    with pytest.raises(HostNotSupported):
        await host.set_auto_merge(str(repo), 7, True, head_sha="fjsha")
    with pytest.raises(HostNotSupported):
        await host.reply_to_thread(str(repo), 7, "31", "Reply text", head_sha="fjsha")
    with pytest.raises(HostNotSupported):
        await host.set_ready(str(repo), 9, head_sha="cachesha")

    await host.merge_request(str(repo), 7, head_sha="fjsha", squash=True)
    for merge_conflict in ("HTTP 409: head_commit_id does not match", "HTTP 409: geändert"):
        with pytest.raises(HostConflict):
            await host.merge_request(str(repo), 7, head_sha="fjsha", squash=True)
    merge_conflict = ""

    await host.set_ready(str(repo), 7, head_sha="fjsha")
    await host.set_reviewers(str(repo), 7, ["sam"], head_sha="fjsha")
    await host.update_base(str(repo), 7, "main", head_sha="fjsha")
    cmds = [call[0] for call in cli.calls]
    assert any(c[:5] == ["tea", "api", "-X", "POST", "repos/me/plums/pulls/7/merge"] for c in cmds)
    assert any("--title=Forgejo PR" in c for c in cmds)
    assert not any(c[:2] == ["tea", "comment"] for c in cmds)
    assert any("repos/me/plums/pulls/7/requested_reviewers" in c for c in cmds)
    assert any(c[:4] == ["tea", "api", "-X", "PATCH"] for c in cmds)

    # Filtered issues scan across pages and full body text beyond excerpt limit.
    filtered = await host.list_issues(str(repo), query="needle")
    assert [i.number for i in filtered.issues] == [1]
    await host.create_issue(str(repo), "New")
    updated = await host.update_issue(str(repo), 1, state="closed", labels=["done"])
    assert updated.state == "closed"

    # publish_repo keeps tea login profile separate from Forgejo owner name.
    published = await host.publish_repo(str(repo), "plums", visibility="private", account="codeberg")
    assert published.name == "alice/plums" and published.account == "codeberg"

    # Missing Forgejo username refuses filtered view instead of returning unfiltered PRs.
    login_rows[:] = [{"name": "codeberg", "user": "", "active": True}]
    with pytest.raises(HostAuthError):
        await host.list_requests(str(repo), view="mine")


async def test_auth_error_and_host_detection(repo: Path, cli: FakeCLI, monkeypatch: pytest.MonkeyPatch) -> None:
    def auth_fail(argv: list[str], _given: str | None) -> tuple[int, str, str]:
        if argv[0] == "git":
            res = subprocess.run(argv, cwd=repo, capture_output=True, text=True)
            return res.returncode, res.stdout, res.stderr
        return 1, "", "HTTP 401: Unauthorized"

    cli.handler = auth_fail
    with pytest.raises(HostAuthError, match="gh auth login"):
        await GitHubHost().view_request(str(repo), 214)

    assert isinstance(await host_for_folder(str(repo)), GitHubHost)
    _git(repo, "remote", "set-url", "origin", "https://gitlab.internal/me/plums.git")
    assert isinstance(await host_for_folder(str(repo)), GitLabHost)
    _git(repo, "remote", "set-url", "origin", "https://codeberg.org/me/plums.git")
    assert isinstance(await host_for_folder(str(repo)), ForgejoHost)
    _git(repo, "remote", "set-url", "origin", "https://git.internal/me/plums.git")
    assert await host_for_folder(str(repo)) is None
    assert isinstance(await host_for_folder(str(repo), host_kind="forgejo"), ForgejoHost)

    async def missing_cli(_cli: str) -> bool:
        return False

    monkeypatch.setattr("hypergravity_server.hosts.cli_installed", missing_cli)
    status = await host_status(str(repo), host_kind="gitlab")
    assert status.kind == "gitlab" and status.installed is False and status.signed_in is False
