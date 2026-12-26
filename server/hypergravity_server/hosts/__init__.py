"""Git host adapters for GitHub (`gh`), GitLab (`glab`), and Forgejo or Gitea (`tea`)."""

from __future__ import annotations

from .. import git_run, git_work
from .base import (
    MAX_WATCH_ROUNDS,
    PAGE_SIZE,
    CheckItem,
    Host,
    HostAuthError,
    HostConflict,
    HostKind,
    HostNotFound,
    HostNotSupported,
    HostProblem,
    HostStatus,
    Issue,
    IssuePage,
    IssueState,
    PublishedRepo,
    PullRequestDetail,
    PullRequestPage,
    PullRequestSummary,
    RequestAction,
    RequestView,
    ReviewThread,
    cli_installed,
)
from .forgejo import ForgejoHost
from .github import GitHubHost
from .gitlab import GitLabHost

__all__ = [
    "MAX_WATCH_ROUNDS",
    "PAGE_SIZE",
    "CheckItem",
    "ForgejoHost",
    "GitHubHost",
    "GitLabHost",
    "Host",
    "HostAuthError",
    "HostConflict",
    "HostKind",
    "HostNotFound",
    "HostNotSupported",
    "HostProblem",
    "HostStatus",
    "Issue",
    "IssuePage",
    "IssueState",
    "PublishedRepo",
    "PullRequestDetail",
    "PullRequestPage",
    "PullRequestSummary",
    "RequestAction",
    "RequestView",
    "ReviewThread",
    "host_for_folder",
    "host_for_kind",
    "host_status",
]

_HOSTS: dict[HostKind, Host] = {
    "github": GitHubHost(),
    "gitlab": GitLabHost(),
    "forgejo": ForgejoHost(),
}


def host_for_kind(kind: HostKind) -> Host:
    return _HOSTS[kind]


async def host_for_folder(folder: str, *, host_kind: HostKind | None = None) -> Host | None:
    branch = await git_work.current_branch(folder)
    server = await git_work._remote_of(folder, branch)
    remote = git_work._plain_remote(await git_run.ask(folder, "remote", "get-url", server or "origin"))
    kind = git_work._host_of(remote, host_kind)
    return _HOSTS[kind] if kind is not None else None


async def host_status(
    folder: str,
    *,
    host_kind: HostKind | None = None,
    account: str | None = None,
) -> HostStatus:
    host = await host_for_folder(folder, host_kind=host_kind)
    if host is None:
        if host_kind is None:
            return HostStatus()
        host = host_for_kind(host_kind)
    if not await cli_installed(host.cli):
        return HostStatus(kind=host.kind, cli=host.cli, installed=False, signed_in=False)
    return await host.status(folder, account=account)
