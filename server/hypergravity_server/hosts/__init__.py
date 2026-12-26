"""Git host adapters for GitHub (`gh`), GitLab (`glab`), and Forgejo or Gitea (`tea`)."""

from __future__ import annotations

import pkgutil
from importlib import import_module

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

def _discover() -> dict[str, Host]:
    adapters: dict[str, Host] = {}
    for module in pkgutil.iter_modules(__path__):
        if module.name.startswith("_"):
            continue
        adapter = getattr(import_module(f"{__name__}.{module.name}"), "ADAPTER", None)
        if adapter is None:
            continue
        if adapter.id in adapters:
            raise ValueError("Duplicate host adapter")
        adapters[adapter.id] = adapter
    return dict(sorted(adapters.items(), key=lambda pair: pair[1].priority))


ADAPTERS = _discover()
_HOSTS = {key: host for key, host in ADAPTERS.items() if host.supports_pull_requests}


def host_for_kind(kind: HostKind) -> Host:
    return _HOSTS[kind]


async def host_for_folder(folder: str, *, host_kind: HostKind | None = None) -> Host | None:
    branch = await git_work.current_branch(folder)
    server = await git_work._remote_of(folder, branch)
    remote = git_work._plain_remote(await git_run.ask(folder, "remote", "get-url", server or "origin"))
    if not remote:
        return None
    if host_kind:
        host = _HOSTS[host_kind]
        return None if host_kind == "bitbucket" and not host.matches_remote(remote) else host
    return next((host for host in _HOSTS.values() if host.matches_remote(remote)), None)


async def host_status(
    folder: str,
    *,
    host_kind: HostKind | None = None,
    account: str | None = None,
    host_url: str | None = None,
    bitbucket_account: str | None = None,
) -> HostStatus:
    host = await host_for_folder(folder, host_kind=host_kind)
    if host is None:
        if host_kind in (None, "bitbucket"):
            return HostStatus()
        host = host_for_kind(host_kind)
    if host.kind == "bitbucket":
        return await host.for_project(host_url, None).status(folder, account=bitbucket_account or account)
    if not await cli_installed(host.cli):
        return HostStatus(kind=host.kind, cli=host.cli, installed=False, signed_in=False)
    return await host.status(folder, account=account)
