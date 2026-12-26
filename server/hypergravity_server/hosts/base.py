"""Shared types, validation, scrubbing, and interface for Git host CLI adapters."""

from __future__ import annotations

import html
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, Literal, TypeVar
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from .. import git_run, git_work, words
from ..agents.programs import find_program
from ..files.hiding import without_secrets
from ..files.net import get_global_values
from ..git_run import GitProblem
from ..hyg.words import plain
from ..models import WorkRequest

HostKind = git_work.HostKind
RequestView = Literal["mine", "review", "open"]
IssueState = Literal["open", "closed", "all"]
RequestState = Literal["open", "merged", "closed"]
WaitsFor = Literal["checks", "review", "changes", "clash", "draft"]
RequestAction = Literal[
    "merge",
    "squash",
    "ready",
    "close",
    "reopen",
    "auto_merge",
    "reply",
    "reviewers",
    "watch",
    "update_base",
]

PAGE_SIZE = 30
MAX_WATCH_ROUNDS = 3
MAX_LOG_CHARS = 8000
BODY_EXCERPT_CHARS = 280
_MAX_URL_CHARS = 2000

_HANDLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")
_ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,100}$")
_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")
_THREAD_ID_RE = re.compile(r"^[A-Za-z0-9_=-]{1,200}$")
_URL_NUMBER_RE = re.compile(r"/(\d+)/?(?:[?#].*)?$")
_LOGGED_IN_RE = re.compile(
    r"Logged in to\s+\S+\s+(?:account|as)\s+([A-Za-z0-9._@-]+)",
    re.IGNORECASE,
)
_AUTH_ERROR_PARTS = (
    "auth login",
    "login add",
    "not logged in",
    "no login",
    "http 401",
    "http 403",
    "403 forbidden",
    "401 unauthorized",
    "unauthorized",
    "authentication failed",
    "bad credentials",
    "invalid token",
)
_NOT_FOUND_PARTS = (
    "no pull requests found",
    "no merge requests",
    "not found",
    "http 404",
    "could not resolve to a pullrequest",
    "does not exist",
)

T = TypeVar("T")


class HostProblem(GitProblem):
    """A host CLI command failed or returned unusable output."""


class HostAuthError(HostProblem):
    """The user is not signed in to the host CLI."""


class HostConflict(HostProblem):
    """The pull request state or head commit moved before the action ran."""


class HostNotFound(HostProblem):
    """The requested pull request or issue was not found."""


class HostNotSupported(HostProblem):
    """This host CLI does not support the requested action."""


class HostStatus(BaseModel):
    kind: HostKind | None = None
    cli: str | None = None
    installed: bool = False
    signed_in: bool = False
    account: str | None = None
    username: str | None = None
    accounts: list[str] = Field(default_factory=list)


class CheckItem(BaseModel):
    name: str
    workflow: str = ""
    state: Literal["passed", "failed", "pending"] = "pending"
    conclusion: str = ""
    url: str | None = None
    at: str | None = None
    details: str = ""
    run_id: str | None = None


class ReviewThread(BaseModel):
    id: str
    path: str | None = None
    line: int | None = None
    author: str = ""
    body: str = ""
    resolved: bool = False
    at: str | None = None
    comment_id: str | None = None
    outdated: bool = False


class PullRequestDetail(BaseModel):
    number: int
    url: str
    title: str = ""
    body: str = ""
    state: RequestState = "open"
    is_draft: bool = False
    head: str = ""
    base: str = ""
    head_sha: str | None = None
    author: str = ""
    failed: int = 0
    waits_for: WaitsFor | None = None
    unresolved_comments: int = 0
    checks: list[CheckItem] = Field(default_factory=list)
    threads: list[ReviewThread] = Field(default_factory=list)
    reviewers: list[str] = Field(default_factory=list)
    auto_merge: bool = False
    mergeable: Literal["mergeable", "conflicting", "unknown"] = "unknown"
    host: HostKind | None = None
    updated_at: str | None = None

    def to_work_request(self) -> WorkRequest:
        return WorkRequest(
            number=self.number,
            url=self.url,
            state=self.state,
            failed=self.failed,
            waits_for=self.waits_for,
        )


class PullRequestSummary(BaseModel):
    number: int
    url: str
    title: str
    state: RequestState = "open"
    is_draft: bool = False
    head: str = ""
    base: str = ""
    head_sha: str | None = None
    author: str = ""
    failed: int = 0
    waits_for: WaitsFor | None = None
    unresolved_comments: int = 0
    updated_at: str | None = None


class PullRequestPage(BaseModel):
    requests: list[PullRequestSummary] = Field(default_factory=list)
    page: int = 1
    has_more: bool = False
    host: HostKind | None = None


class Issue(BaseModel):
    number: int | str
    tracker: str | None = None
    title: str
    state: Literal["open", "closed"] = "open"
    labels: list[str] = Field(default_factory=list)
    url: str = ""
    body_excerpt: str = ""
    author: str = ""
    updated_at: str | None = None


class IssuePage(BaseModel):
    tracker: str | None = None
    issues: list[Issue] = Field(default_factory=list)
    page: int = 1
    has_more: bool = False
    host: HostKind | None = None


class PublishedRepo(BaseModel):
    url: str
    name: str
    visibility: Literal["private", "public"]
    host: HostKind
    account: str | None = None


def clean_host_text(text: str | None, *, limit: int = 0, single_line: bool = False) -> str:
    """Removes terminal escape codes, control chars, and secret-shaped values from host text."""
    if not text:
        return ""
    text = re.sub(r"<[a-zA-Z/][^<>]*>", "", html.unescape(text)) if "<" in text or "&lt;" in text else text
    if values := get_global_values():
        text = values.out_of(text)
    if single_line:
        cleaned = words.clean_said(text)
    else:
        stripped = words._DCS_CODES.sub("", words._OSC_CODES.sub("", text))
        stripped = words._ESC_CODES.sub("", words._ANSI_CODES.sub("", stripped))
        normalized = stripped.replace("\r\n", "\n").replace("\r", "\n")
        safe = "".join(ch if ch.isprintable() or ch in ("\n", "\t") else " " for ch in normalized)
        cleaned = without_secrets(plain(safe, strict=False)).strip()
    if values:
        cleaned = values.out_of(cleaned)
    if limit > 0 and len(cleaned) > limit:
        return cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def clean_url(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = plain(raw.strip(), strict=True)
    if not cleaned or len(cleaned) > _MAX_URL_CHARS or any(ch.isspace() for ch in cleaned):
        return ""
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return ""
    if parsed.username is not None or not parsed.hostname or "\\" in cleaned or clean_host_text(cleaned) != cleaned:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    return cleaned


def check_number(number: int, *, what: str = "pull request") -> int:
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise HostProblem(words.host_missing_field(f"a valid {what} number"))
    return number


def check_ref(value: str, *, what: str = "branch") -> str:
    cleaned = value.strip()
    if (
        not cleaned
        or cleaned.startswith("-")
        or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)
        or ".." in cleaned
    ):
        raise HostProblem(words.host_missing_field(f"a valid {what} name"))
    return cleaned


def check_thread_id(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned.startswith("-") or not _THREAD_ID_RE.fullmatch(cleaned):
        raise HostProblem(words.host_missing_field("a valid comment thread"))
    return cleaned


def check_handle(value: str, *, what: str = "reviewer") -> str:
    cleaned = value.strip().lstrip("@")
    if not cleaned or not _HANDLE_RE.fullmatch(cleaned):
        raise HostProblem(words.host_missing_field(f"a valid {what} name"))
    return cleaned


def check_account(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _ACCOUNT_RE.fullmatch(cleaned):
        raise HostProblem(words.host_missing_field("a valid host account"))
    return cleaned


def check_repo_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned in (".", "..") or not _REPO_NAME_RE.fullmatch(cleaned):
        raise HostProblem(words.host_missing_field("a valid repository name"))
    return cleaned


def check_label(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned.startswith("-") or "\0" in cleaned or "\n" in cleaned or "\r" in cleaned:
        raise HostProblem(words.host_missing_field("a valid label"))
    return cleaned


def check_non_empty(value: str, *, what: str) -> str:
    cleaned = value.strip()
    if not cleaned or "\0" in cleaned:
        raise HostProblem(words.host_missing_field(what))
    return cleaned


def refuse_host_secrets(text: str, *, what: str, where: str) -> None:
    """Blocks outgoing host text that looks like a secret before invoking any CLI."""
    if not text:
        return
    if (values := get_global_values()) and values.out_of(text) != text:
        raise HostProblem(words.host_secret_in_text(what, where))
    try:
        git_work.refuse_secrets_in_text(text, where=where)
    except GitProblem as exc:
        raise HostProblem(words.host_secret_in_text(what, where)) from exc


def is_auth_error(text: str) -> bool:
    low = text.lower()
    return any(part in low for part in _AUTH_ERROR_PARTS)


def is_not_found_error(text: str) -> bool:
    low = text.lower()
    return any(part in low for part in _NOT_FOUND_PARTS)


def extract_number_from_url(text: str) -> int | None:
    for word in text.split():
        if match := _URL_NUMBER_RE.search(word):
            number = int(match.group(1))
            if number >= 1:
                return number
    return None


def clean_log_tail(raw: str, *, limit: int) -> str:
    """Keeps the tail of a log without splitting a leading line that could hold a partial secret."""
    if not raw or limit <= 0:
        return ""
    window = max(limit * 4, 16_000)
    tail = raw
    if len(tail) > window:
        tail = tail[-window:]
        if "\n" in tail:
            tail = tail.split("\n", 1)[1]
    cleaned = clean_host_text(tail)
    if len(cleaned) > limit:
        cleaned = cleaned[-limit:]
        if "\n" in cleaned:
            cleaned = cleaned.split("\n", 1)[1]
    return cleaned.strip()


def slice_page(
    items: list[T],
    page: int,
    page_size: int,
    *,
    offset_applied: bool = False,
) -> tuple[list[T], bool]:
    safe_page = max(1, page)
    safe_size = max(1, min(PAGE_SIZE, page_size))
    if offset_applied:
        return items[:safe_size], len(items) > safe_size
    start = (safe_page - 1) * safe_size
    page_items = items[start : start + safe_size]
    return page_items, len(items) > start + safe_size


def parse_json(out: str, cli: str) -> Any:
    try:
        return json.loads(out)
    except ValueError as exc:
        raise HostProblem(words.host_invalid_reply(cli)) from exc


def parse_auth_accounts(text: str) -> tuple[bool, str | None, list[str]]:
    """Extracts signed-in status, active account, and known account names from `auth status` output."""
    accounts: list[str] = []
    active: str | None = None
    for line in text.splitlines():
        if match := _LOGGED_IN_RE.search(line):
            user = match.group(1)
            if user not in accounts:
                accounts.append(user)
            if "(active)" in line.lower() or active is None:
                active = user
    return bool(accounts), active, accounts


async def repo_slug(folder: str) -> str | None:
    """Returns `owner/repo` (or GitLab group path) from the current branch's remote."""
    branch = await git_work.current_branch(folder)
    server = await git_work._remote_of(folder, branch)
    remote = git_work._plain_remote(await git_run.ask(folder, "remote", "get-url", server or "origin"))
    if not remote or "/" not in remote:
        return None
    slug = remote.split("/", 1)[1].strip("/")
    parts = [part for part in slug.split("/") if part]
    if len(parts) < 2 or any(part in (".", "..") or part.startswith("-") or any(ch.isspace() for ch in part) for part in parts):
        return None
    return "/".join(parts)


async def run_host(
    argv: list[str],
    folder: str,
    host: Host,
    *,
    action: str,
    limit: float = 30,
    given: str | None = None,
    env: dict[str, str] | None = None,
    allow_not_found: bool = False,
    checked_head_for: int | None = None,
) -> tuple[int, str, str]:
    try:
        code, out, err = await git_run.run(argv, folder, limit=limit, given=given, env=env)
    except FileNotFoundError as exc:
        raise HostProblem(words.host_not_installed(host.name, host.cli)) from exc
    except GitProblem as exc:
        raise HostProblem(words.host_action_failed(host.name, action, clean_host_text(str(exc)))) from exc
    if code == 0:
        return code, out, err
    combined = f"{err}\n{out}"
    if is_auth_error(combined):
        raise HostAuthError(words.host_not_signed_in(host.name, host.login_command))
    # Check the CLI response before it becomes a translated error.
    if checked_head_for is not None and re.search(r"\b(?:409|head_commit_id)\b", combined, re.I):
        raise HostConflict(words.host_head_moved(checked_head_for))
    if allow_not_found and is_not_found_error(combined):
        return code, out, err
    if is_not_found_error(combined):
        raise HostNotFound(words.host_action_failed(host.name, action, clean_host_text(err or out)))
    raise HostProblem(words.host_action_failed(host.name, action, clean_host_text(err or out)))


async def cli_installed(cli: str) -> bool:
    return find_program(cli, await git_work.search_path()) is not None


async def ensure_clean_history_for_publish(folder: str) -> None:
    if await git_work.tip_of(folder, "HEAD") is not None:
        await git_work.refuse_keys_in(folder, None, "HEAD")


class Host(ABC):
    kind: HostKind
    cli: str
    name: str
    login_command: str

    priority = 100
    supports_issues = True
    supports_pull_requests = True
    auth_kind = "cli"

    @property
    def id(self) -> str:
        return self.kind

    def matches_remote(self, url: str) -> bool:
        return git_work._host_of(git_work._plain_remote(url)) == self.kind

    def for_project(self, url: str | None, project: str | None) -> Host:
        """Issue-only adapters can return a bound copy without mutating the registry."""
        return self

    async def link_pr(self, folder: str, number: int, url: str, *, account: str | None = None) -> None:
        raise HostNotSupported(words.HOST_NO_REMOTE)

    async def require_head(
        self,
        folder: str,
        number: int,
        head_sha: str | None,
        *,
        account: str | None = None,
    ) -> PullRequestDetail:
        check_number(number)
        current = await self.view_request(folder, number, account=account)
        if current is None:
            raise HostNotFound(words.host_request_not_found(self.name, number))
        if head_sha is not None and current.head_sha != head_sha:
            raise HostConflict(words.host_head_moved(number))
        return current

    @abstractmethod
    async def status(self, folder: str, *, account: str | None = None) -> HostStatus: ...

    @abstractmethod
    async def view_request(
        self,
        folder: str,
        ref: str | int,
        *,
        tip: str | None = None,
        account: str | None = None,
        include_threads: bool = False,
    ) -> PullRequestDetail | None: ...

    @abstractmethod
    async def check_logs(
        self, folder: str, detail: PullRequestDetail, *, account: str | None = None
    ) -> str: ...

    @abstractmethod
    async def list_requests(
        self,
        folder: str,
        *,
        view: RequestView = "open",
        page: int = 1,
        page_size: int = PAGE_SIZE,
        account: str | None = None,
    ) -> PullRequestPage: ...

    @abstractmethod
    async def merge_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        squash: bool = False,
        account: str | None = None,
    ) -> None: ...

    @abstractmethod
    async def set_ready(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None: ...

    @abstractmethod
    async def close_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None: ...

    @abstractmethod
    async def reopen_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None: ...

    @abstractmethod
    async def set_auto_merge(
        self,
        folder: str,
        number: int,
        enabled: bool,
        *,
        head_sha: str | None = None,
        squash: bool = False,
        account: str | None = None,
    ) -> None: ...

    @abstractmethod
    async def reply_to_thread(
        self,
        folder: str,
        number: int,
        thread_id: str,
        body: str,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None: ...

    @abstractmethod
    async def set_reviewers(
        self,
        folder: str,
        number: int,
        reviewers: list[str],
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None: ...

    @abstractmethod
    async def update_base(
        self,
        folder: str,
        number: int,
        base: str,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None: ...

    @abstractmethod
    async def list_issues(
        self,
        folder: str,
        *,
        query: str = "",
        state: IssueState = "open",
        page: int = 1,
        page_size: int = PAGE_SIZE,
        account: str | None = None,
    ) -> IssuePage: ...

    @abstractmethod
    async def create_issue(
        self,
        folder: str,
        title: str,
        body: str = "",
        *,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue: ...

    @abstractmethod
    async def update_issue(
        self,
        folder: str,
        number: int,
        *,
        state: Literal["open", "closed"] | None = None,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue: ...

    @abstractmethod
    async def publish_repo(
        self,
        folder: str,
        name: str,
        *,
        visibility: Literal["private", "public"] = "private",
        account: str | None = None,
        owner: str | None = None,
        approved_hooks: Mapping[str, str] | None = None,
        skip_hooks: bool = False,
    ) -> PublishedRepo: ...
