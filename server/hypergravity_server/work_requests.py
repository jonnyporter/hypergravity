"""Tracks pull requests, stacks, and issues across GitHub, GitLab, and Forgejo.

Polling runs only for pushed branches not yet in main, more often while an app has the session
open. When `watch_auto_fix` is enabled for a pull request, new failures or review comments taint
the session before waking the agent locally (capped at 3 rounds, never pushing or replying).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from . import git_run, git_work, words
from .git_run import GitProblem
from .git_work import PullRequest
from .files.net import get_global_values
from .hosts.base import clean_host_text, clean_url
from .hosts import (
    ADAPTERS,
    PAGE_SIZE,
    CheckItem,
    Host,
    HostConflict,
    HostKind,
    HostNotFound,
    HostProblem,
    HostStatus,
    Issue,
    IssuePage,
    IssueState,
    PublishedRepo,
    PullRequestDetail,
    PullRequestPage,
    RequestAction,
    RequestView,
    ReviewThread,
    host_for_folder,
    host_for_kind,
    host_status,
)
from .hosts.base import clean_host_text, clean_url, refuse_host_secrets
from .hosts.github import read_pull_request as _read_github_pr
from .models import Asked, SessionSummary, WorkRequest
from .work import IDLE_ROUNDS, Facts, WorkRecord, active_guard_findings
from .work_agreed import _fresh_values, _merge_net_values

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

_WHILE_OPEN, _OTHERWISE = 60.0, 600.0
# How long it sleeps at most, so that it notices when an app opens a session.
_LONGEST_SLEEP = 10.0
_HEAD_REQUIRED_ACTIONS = frozenset({
    "merge",
    "squash",
    "ready",
    "close",
    "reopen",
    "auto_merge",
    "reply",
    "reviewers",
    "update_base",
})
_WatchFingerprint = tuple[
    str | None,
    int,
    str | None,
    tuple[tuple[str, str, str], ...],
    tuple[tuple[str, str, str], ...],
]


class SessionRequestDetail(BaseModel):
    request: WorkRequest
    title: str = ""
    body: str = ""
    state: Literal["open", "merged", "closed"] = "open"
    is_draft: bool = False
    head: str = ""
    base: str = ""
    head_sha: str | None = None
    author: str = ""
    host: HostKind | None = None
    unresolved_comments: int = 0
    mergeable: Literal["mergeable", "conflicting", "unknown"] = "unknown"
    checks: list[CheckItem] = Field(default_factory=list)
    threads: list[ReviewThread] = Field(default_factory=list)
    reviewers: list[str] = Field(default_factory=list)
    auto_merge: bool = False
    watch_auto_fix: bool = False
    watch_rounds: int = 0
    watch_stopped: bool = False


def read(answer: dict[str, Any], tip: str | None) -> WorkRequest | None:
    """What `gh pr view` says, or `None` if it is about work from before."""
    detail = _read_github_pr(answer, tip)
    return detail.to_work_request() if detail is not None else None


class WorkRequests:
    def __init__(self, agent: AgentRunner, keeper: WorkKeeper) -> None:
        self._agent = agent
        self._keeper = keeper
        self._asked: dict[str, float] = {}
        self._loop: asyncio.Task[None] | None = None
        self._watch_enabled: dict[str, bool] = {}
        self._watch_rounds: dict[str, int] = {}
        self._last_watched: dict[str, _WatchFingerprint] = {}
        self._wake_tasks: dict[str, asyncio.Task[None]] = {}

    def begin(self) -> None:
        """Whenever more is known about a folder. As long as there is nothing to ask, nothing runs."""
        if (self._loop is None or self._loop.done()) and self._next() is not None:
            self._loop = self._keeper.in_background(self._ask_again_and_again())

    async def opened(self, session_id: str, made: PullRequest) -> None:
        """A person has just opened one, or pushed to it."""
        self._asked.pop(session_id, None)
        self._last_watched.pop(session_id, None)
        self._watch_rounds.pop(session_id, None)
        record = self._keeper.record_of(session_id)
        if record is not None:
            _set_record_watch_rounds(record, 0)
            record.watch_stopped = False
            # What was already tried stays known for the same request, so a push that changed nothing counts.
            if record.request is not None and record.request.number != made.number:
                _forget_watch(record)
            await self._keep(session_id, WorkRequest(number=made.number, url=made.url, waits_for="checks"))
        self._keeper.look_soon(session_id)

    def watch_enabled(self, session_id: str) -> bool:
        return self._watch_enabled.get(session_id, False)

    def watch_rounds(self, session_id: str) -> int:
        record = self._keeper.record_of(session_id)
        if record is not None and "watch_rounds" in type(record).model_fields:
            return int(getattr(record, "watch_rounds", 0))
        return self._watch_rounds.get(session_id, 0)

    def watch_stopped(self, session_id: str) -> bool:
        record = self._keeper.record_of(session_id)
        return record is not None and record.watch_stopped

    def _shown_rounds(self, session_id: str) -> int:
        """Older apps say that it has stopped from three rounds on, and only then."""
        rounds = self.watch_rounds(session_id)
        return max(3, rounds) if self.watch_stopped(session_id) else min(2, rounds)

    def set_watch(self, session_id: str, enabled: bool) -> bool:
        self._watch_enabled[session_id] = enabled
        self._asked.pop(session_id, None)
        # Switching it on, also again after it stopped, starts afresh.
        self._last_watched.pop(session_id, None)
        if enabled and (record := self._keeper.record_of(session_id)) is not None:
            _forget_watch(record)
        self.begin()
        return enabled

    def _project_host(self, path: str | None) -> tuple[HostKind | None, str | None]:
        if not path:
            return None, None
        project = self._keeper._chosen.of(path)
        return project.host_kind, project.host_account

    async def _require_host(self, path: str, *, host_kind: HostKind | None = None) -> tuple[Host, str | None]:
        configured_kind, account = self._project_host(path)
        host = await host_for_folder(path, host_kind=host_kind or configured_kind)
        if host is None:
            raise HostProblem(words.HOST_NO_REMOTE)
        if host.kind == "bitbucket":
            url, account = self._keeper._chosen.of(path).bitbucket_binding()
            host = host.for_project(url, None)
        return host, account

    async def host_status(self, path: str) -> HostStatus:
        configured_kind, account = self._project_host(path)
        url, cloud_account = self._keeper._chosen.of(path).bitbucket_binding()
        return await host_status(path, host_kind=configured_kind, account=account,
                                 host_url=url, bitbucket_account=cloud_account)

    async def detail(self, session_id: str) -> SessionRequestDetail:
        record = self._keeper.record_of(session_id)
        if record is None or not record.folder:
            raise HostNotFound(words.NOT_OFFERED)
        facts = record.facts
        ref: str | int | None = (
            record.request.number if record.request is not None and record.request.number > 0
            else facts.branch if facts is not None and facts.branch and not facts.is_on_target
            else None
        )
        if ref is None:
            raise HostNotFound(words.NOT_OFFERED)
        host, account = await self._require_host(record.project or record.folder)
        found = await host.view_request(
            record.folder,
            ref,
            tip=facts.tip if facts is not None else None,
            account=account,
            include_threads=True,
        )
        if found is None:
            await self._keep(session_id, None)
            raise HostNotFound(words.NOT_OFFERED)
        await self._keep(session_id, found.to_work_request())
        scrub = await self._project_scrubber(session_id, record.folder, record.project)
        if scrub is None:
            raise HostProblem(words.HOST_SCRUB_FAILED)
        return self._to_session_detail(session_id, found, scrub=scrub)

    async def act(
        self,
        session_id: str,
        action: RequestAction,
        *,
        head_sha: str | None = None,
        thread_id: str | None = None,
        body: str | None = None,
        enabled: bool | None = None,
        reviewers: list[str] | None = None,
        base: str | None = None,
        squash: bool = False,
        reviewed: list[str] | None = None,
    ) -> SessionRequestDetail:
        record = self._keeper.record_of(session_id)
        if record is None or record.request is None or not record.folder:
            raise HostNotFound(words.NOT_OFFERED)
        if action in {"merge", "squash"} or (action == "auto_merge" and enabled):
            findings = active_guard_findings(record)
            if findings and (action == "auto_merge" or any(f.clear for f in findings)
                             or reviewed != [f.id for f in findings]):
                raise HostConflict(words.TEST_REVIEW)
        if action == "watch":
            if enabled is None:
                raise HostProblem(words.host_missing_field("a watch setting"))
            self.set_watch(session_id, enabled)
            await self._keeper.save(session_id)
            self._keeper.look_soon(session_id)
            return await self.detail(session_id)
        if action in _HEAD_REQUIRED_ACTIONS and head_sha is None:
            raise HostConflict(words.HOST_HEAD_REQUIRED)
        number = record.request.number
        host, account = await self._require_host(record.project or record.folder)
        if action == "merge":
            await host.merge_request(record.folder, number, head_sha=head_sha, squash=False, account=account)
        elif action == "squash":
            await host.merge_request(record.folder, number, head_sha=head_sha, squash=True, account=account)
        elif action == "ready":
            await host.set_ready(record.folder, number, head_sha=head_sha, account=account)
        elif action == "close":
            await host.close_request(record.folder, number, head_sha=head_sha, account=account)
        elif action == "reopen":
            await host.reopen_request(record.folder, number, head_sha=head_sha, account=account)
        elif action == "auto_merge":
            if enabled is None:
                raise HostProblem(words.host_missing_field("an auto-merge setting"))
            await host.set_auto_merge(
                record.folder, number, enabled, head_sha=head_sha, squash=squash, account=account
            )
        elif action == "reply":
            if not thread_id or not body:
                raise HostProblem(words.host_missing_field("a thread and reply"))
            refuse_host_secrets(body, what="pull request", where="reply")
            scrub = await self._project_scrubber(session_id, record.folder, record.project)
            if scrub is None:
                raise HostProblem(words.host_secret_scan_failed("pull request", "reply"))
            if scrub(body) != body:
                raise HostProblem(words.host_secret_in_text("pull request", "reply"))
            await host.reply_to_thread(
                record.folder, number, thread_id, body, head_sha=head_sha, account=account
            )
        elif action == "reviewers":
            if not reviewers:
                raise HostProblem(words.host_missing_field("at least 1 reviewer"))
            await host.set_reviewers(record.folder, number, reviewers, head_sha=head_sha, account=account)
        elif action == "update_base":
            if not base:
                raise HostProblem(words.host_missing_field("a target branch"))
            await host.update_base(record.folder, number, base, head_sha=head_sha, account=account)
        else:
            raise HostProblem(words.NOT_OFFERED)

        self._asked.pop(session_id, None)
        refreshed = await host.view_request(
            record.folder, number, account=account, include_threads=True
        )
        if refreshed is not None:
            await self._keep(session_id, refreshed.to_work_request())
            if refreshed.state != "open":
                self._keeper.look_soon(session_id)
            scrub = await self._project_scrubber(session_id, record.folder, record.project)
            if scrub is None:
                return SessionRequestDetail(
                    request=refreshed.to_work_request(),
                    state=refreshed.state,
                    host=host.kind,
                    watch_auto_fix=self.watch_enabled(session_id),
                    watch_rounds=self._shown_rounds(session_id),
                    watch_stopped=self.watch_stopped(session_id),
                )
            return self._to_session_detail(session_id, refreshed, scrub=scrub)
        return SessionRequestDetail(
            request=record.request,
            host=host.kind,
            watch_auto_fix=self.watch_enabled(session_id),
            watch_rounds=self._shown_rounds(session_id),
            watch_stopped=self.watch_stopped(session_id),
        )

    async def list_requests(
        self,
        path: str,
        *,
        view: RequestView = "open",
        page: int = 1,
    ) -> PullRequestPage:
        host, account = await self._require_host(path)
        return await host.list_requests(path, view=view, page=page, page_size=PAGE_SIZE, account=account)

    async def open_request(
        self,
        path: str,
        number: int,
        *,
        own_copy: bool = True,
        create_session: Callable[[str, str, str | None], Awaitable[SessionSummary]] | None = None,
    ) -> tuple[SessionSummary, PullRequestDetail]:
        host, account = await self._require_host(path)
        found = await host.view_request(path, number, account=account, include_threads=True)
        if found is None:
            raise HostNotFound(words.host_request_not_found(host.name, number))
        base_commit = await _fetch_request_commit(path, host, found)
        label = "MR" if host.kind == "gitlab" else "PR"
        title = clean_host_text(f"{label} {found.number} {found.title}".strip(), limit=80, single_line=True)
        created_folder: str | None = None
        created_branch: str | None = None
        session_saved = False
        session: SessionSummary | None = None
        try:
            if create_session is not None:
                session = await create_session(title, path, base_commit)
            else:
                session_id = uuid.uuid4().hex
                if own_copy:
                    created_folder = await git_work.make_copy(path, session_id, base_commit=base_commit)
                    created_branch = await git_work.current_branch(created_folder)
                folder = created_folder if own_copy and created_folder is not None else path
                session = await self._agent.db.create_session(
                    session_id=session_id,
                    title=title,
                    workspace_path=folder,
                    copy_of=path if own_copy else None,
                    agent_id="local",
                    agent_mode="agent",
                    model_id="default",
                )
                session_saved = True
            await self._keeper.created(session)
        except BaseException:
            if session_saved and session is not None:
                try:
                    await self._agent.db.delete_session(session.id)
                except Exception:
                    logger.warning("Could not delete session after open_request failure")
            if created_folder is not None:
                await _cleanup_created_copy(path, created_folder, created_branch)
            raise
        await self._keeper.taint(session.id, _pr_taint_source(found, host.name))
        await self._keep(session.id, found.to_work_request())
        return session, found

    async def _tracker(self, path: str, tracker: str | None) -> tuple[Host, str | None]:
        project = self._keeper._chosen.of(path)
        kind = tracker or project.tracker_kind
        if not kind:
            return await self._require_host(path)
        host = ADAPTERS.get(kind)
        if not host or not host.supports_issues:
            raise HostNotFound(words.HOST_NO_REMOTE)
        if kind == project.tracker_kind:
            bound = host.for_project(project.tracker_url, project.tracker_project)
            if kind == "bitbucket" or bound is not host or not host.supports_pull_requests:
                return bound, project.tracker_account
        if not host.supports_pull_requests:
            return host, None
        actual, account = await self._require_host(path)
        if actual.kind != kind:
            raise HostProblem(words.HOST_NO_REMOTE)
        if kind == project.tracker_kind:
            account = project.tracker_account or account
        return actual, account

    @staticmethod
    def _issue_id(host: Host, number: str | int) -> int | str:
        if re.fullmatch(r"[1-9][0-9]{0,17}", str(number)):
            return int(number)
        if host.kind not in ("gitlab", "github", "forgejo", "bitbucket") and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,48}-[1-9][0-9]{0,17}", str(number)):
            return str(number)
        raise HostProblem(words.host_missing_field("a valid issue number"))

    async def issue_source(self, path: str, number: str | int, tracker: str | None) -> str:
        host, _ = await self._tracker(path, tracker)
        checked = self._issue_id(host, number)
        return f"{host.name} issue #{checked}"

    async def link_pr(self, path: str, number: str, url: str, tracker: str | None) -> dict[str, Any]:
        if (not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?/[\w./~-]+/(?:pull|pulls|merge_requests|pull-requests|_pullRequest)/[1-9][0-9]*", url)
                or clean_url(url) != url or ".." in url.split("/")):
            raise HostProblem(words.host_missing_field("an HTTPS pull request address"))  # words: draft
        scrub = await self._project_scrubber(None, path)
        if not scrub or scrub(url) != url:
            raise HostProblem(words.host_secret_in_text("issue", "link"))
        host, account = await self._tracker(path, tracker)
        await host.link_pr(path, self._issue_id(host, number), url, account=account)
        return {"linked": True, "pr_url": url, "tracker": host.kind, "issue": number}

    @staticmethod
    def _clean_issue(issue: Issue, kind: str, scrub: Callable[[str], str]) -> Issue:
        def clean(text: str) -> str:
            return scrub(clean_host_text(text))

        url = clean_url(issue.url)
        return issue.model_copy(update={
            "tracker": kind, "title": clean(issue.title), "body_excerpt": clean(issue.body_excerpt),
            "author": clean(issue.author), "labels": [clean(label) for label in issue.labels],
            "url": url if scrub(url) == url else "",
            "updated_at": clean(issue.updated_at) if issue.updated_at else None,
        })

    async def list_issues(
        self,
        path: str,
        *,
        query: str = "",
        state: IssueState = "open",
        page: int = 1,
        tracker: str | None = None,
    ) -> IssuePage:
        scrub = await self._project_scrubber(None, path)
        if not scrub or scrub(query) != query or clean_host_text(query) != query.strip():
            raise HostProblem(words.host_secret_in_text("issue", "search"))
        host, account = await self._tracker(path, tracker)
        result = await host.list_issues(path, query=query, state=state, page=page, page_size=PAGE_SIZE, account=account)
        result.tracker = host.kind
        result.issues = [self._clean_issue(issue, host.kind, scrub) for issue in result.issues]
        return result

    async def create_issue(
        self,
        path: str,
        title: str,
        body: str = "",
        *,
        labels: list[str] | None = None,
        tracker: str | None = None,
    ) -> Issue:
        refuse_host_secrets(title, what="issue", where="title")
        refuse_host_secrets(body, what="issue", where="body")
        scrub = await self._project_scrubber(None, path)
        if scrub is None:
            raise HostProblem(words.host_secret_scan_failed("issue", "text"))
        if scrub(title) != title:
            raise HostProblem(words.host_secret_in_text("issue", "title"))
        if body and scrub(body) != body:
            raise HostProblem(words.host_secret_in_text("issue", "body"))
        if labels and any(scrub(lbl) != lbl for lbl in labels):
            raise HostProblem(words.host_secret_in_text("issue", "labels"))
        host, account = await self._tracker(path, tracker)
        issue = await host.create_issue(path, title, body, labels=labels, account=account)
        return self._clean_issue(issue, host.kind, scrub)

    async def update_issue(
        self,
        path: str,
        number: int | str,
        *,
        state: Literal["open", "closed"] | None = None,
        labels: list[str] | None = None,
        tracker: str | None = None,
    ) -> Issue:
        scrub = await self._project_scrubber(None, path)
        if scrub is None:
            raise HostProblem(words.host_secret_scan_failed("issue", "labels"))
        if labels and any(scrub(lbl) != lbl for lbl in labels):
            raise HostProblem(words.host_secret_in_text("issue", "labels"))
        host, account = await self._tracker(path, tracker)
        issue = await host.update_issue(path, self._issue_id(host, number), state=state, labels=labels, account=account)
        return self._clean_issue(issue, host.kind, scrub)

    async def attach_issue(
        self,
        session_id: str,
        number: int | str,
        *,
        path: str | None = None,
        host_name: str | None = None,
        issue: Issue | None = None,
    ) -> str:
        name = host_name
        if not name and path:
            host, _ = await self._tracker(path, issue.tracker if issue else None)
            name = host.name
        source = f"{name} issue #{number}" if name else f"issue #{number}"
        await self._keeper.taint(session_id, source)
        record = self._keeper.record_of(session_id)
        if record is not None and issue is not None and "issue" in type(record).model_fields:
            setattr(record, "issue", issue.model_dump())
            await self._keeper.save(session_id)
        return source

    async def publish_repo(
        self,
        path: str,
        name: str,
        *,
        visibility: Literal["private", "public"] = "private",
        host_kind: HostKind | None = None,
        host_account: str | None = None,
        owner: str | None = None,
        approved_hooks: Mapping[str, str] | None = None,
        skip_hooks: bool = False,
    ) -> PublishedRepo:
        project = self._keeper._chosen.of(path)
        chosen_kind = host_kind or project.host_kind
        if chosen_kind is not None:
            host = host_for_kind(chosen_kind)
        else:
            host = await host_for_folder(path)
            if host is None:
                raise HostProblem(words.HOST_NO_REMOTE)
        return await host.publish_repo(
            path,
            name,
            visibility=visibility,
            account=host_account or project.host_account,
            owner=owner,
            approved_hooks=project.approved_hooks if approved_hooks is None else approved_hooks,
            skip_hooks=skip_hooks,
        )

    def _next(self) -> tuple[float, str] | None:
        """The one to ask about first, and when."""
        times = []
        for id, record in self._keeper.records.items():
            is_open = self._agent.broadcaster.has_listeners(id) or self.watch_enabled(id)
            if _can_be_asked(record, is_open):
                times.append((self._asked.get(id, float("-inf")) + (_WHILE_OPEN if is_open else _OTHERWISE), id))
        return min(times, default=None)

    async def _ask_again_and_again(self) -> None:
        while (following := self._next()) is not None:
            at, id = following
            if (left := at - time.monotonic()) > 0:
                await asyncio.sleep(min(left, _LONGEST_SLEEP))
                continue
            self._asked[id] = time.monotonic()
            record = self._keeper.record_of(id)
            assert record is not None and record.facts is not None
            facts = record.facts
            watching = self.watch_enabled(id)
            try:
                host, account = await self._require_host(record.project or record.folder)
                detail = await host.view_request(
                    record.folder,
                    facts.branch or "",
                    tip=facts.tip,
                    account=account,
                    include_threads=watching,
                )
            except GitProblem as exc:
                logger.info("Host was not asked about %s: %s", id, words.clean_error(str(exc), 200))
                continue
            if self._keeper.record_of(id) is record and record.facts is not None and record.facts.tip == facts.tip:
                await self._keep(id, detail.to_work_request() if detail is not None else None)
                if watching and detail is not None:
                    self._schedule_wake(id, record, host, detail, account=account, expected_tip=facts.tip)

    def _schedule_wake(
        self,
        session_id: str,
        record: WorkRecord,
        host: Host,
        detail: PullRequestDetail,
        *,
        account: str | None = None,
        expected_tip: str | None = None,
    ) -> None:
        existing = self._wake_tasks.get(session_id)
        if existing is not None and not existing.done():
            return
        task = self._keeper.in_background(
            self._maybe_wake(session_id, record, host, detail, account=account, expected_tip=expected_tip)
        )
        self._wake_tasks[session_id] = task
        task.add_done_callback(
            lambda finished, sid=session_id: self._wake_tasks.pop(sid, None)
            if self._wake_tasks.get(sid) is finished
            else None
        )

    async def _keep(self, session_id: str, request: WorkRequest | None) -> None:
        record = self._keeper.record_of(session_id)
        if record is None or record.request == request:
            return
        before, record.request = record.request, request
        if request is not None and _is_a_persons_turn(request) and (before is None or _said(before) != _said(request)):
            self._keeper.is_news(session_id)
        await self._keeper.save(session_id)
        self._keeper.tell(session_id)

    async def _project_scrubber(
        self, session_id: str | None, *folders: str | None
    ) -> Callable[[str], str] | None:
        existing = tuple(dict.fromkeys(folder for folder in folders if folder and os.path.isdir(folder)))
        try:
            if session_id is not None and existing:
                await self._agent.nets.begin(session_id, *existing)
            merged = await _fresh_values(existing) if existing else None
        except (OSError, TimeoutError, GitProblem) as exc:
            logger.warning("Could not initialize secret scanner (%s)", type(exc).__name__)
            return None
        if merged is not None and session_id is not None:
            _merge_net_values(merged, self._agent.nets, session_id)

        def scrub(text: str) -> str:
            if not text:
                return text
            cleaned = merged.out_of(text) if merged is not None else text
            if values := get_global_values():
                cleaned = values.out_of(cleaned)
            return str(self._agent.nets.out_of(session_id, cleaned)) if session_id is not None else cleaned

        return scrub

    def _to_session_detail(
        self,
        session_id: str,
        detail: PullRequestDetail,
        *,
        scrub: Callable[[str], str],
    ) -> SessionRequestDetail:
        scrub_one = lambda text: clean_host_text(scrub(text), single_line=True)
        scrub_multi = lambda text: clean_host_text(scrub(text))
        request = detail.to_work_request()
        request = request.model_copy(update={"url": clean_url(scrub_one(request.url)) if request.url else ""})
        checks = [
            check.model_copy(
                update={
                    "name": scrub_one(check.name),
                    "workflow": scrub_one(check.workflow),
                    "details": scrub_multi(check.details),
                    "url": clean_url(scrub_one(check.url)) or None if check.url else None,
                }
            )
            for check in detail.checks
        ]
        threads = [
            thread.model_copy(
                update={
                    "path": scrub_one(thread.path) if thread.path else None,
                    "author": scrub_one(thread.author),
                    "body": scrub_multi(thread.body),
                }
            )
            for thread in detail.threads
        ]
        return SessionRequestDetail(
            request=request,
            title=scrub_one(detail.title),
            body=scrub_multi(detail.body),
            state=detail.state,
            is_draft=detail.is_draft,
            head=detail.head,
            base=detail.base,
            head_sha=detail.head_sha,
            author=scrub_one(detail.author),
            host=detail.host,
            unresolved_comments=detail.unresolved_comments,
            mergeable=detail.mergeable,
            checks=checks,
            threads=threads,
            reviewers=[scrub_one(r) for r in detail.reviewers],
            auto_merge=detail.auto_merge,
            watch_auto_fix=self.watch_enabled(session_id),
            watch_rounds=self._shown_rounds(session_id),
            watch_stopped=self.watch_stopped(session_id),
        )

    async def _maybe_wake(
        self,
        session_id: str,
        record: WorkRecord,
        host: Host,
        detail: PullRequestDetail,
        *,
        account: str | None = None,
        expected_tip: str | None = None,
    ) -> bool:
        """Wakes the session's agent for new PR failures or comments after tainting it."""
        if expected_tip is None and record.facts is not None:
            expected_tip = record.facts.tip

        def still_valid() -> bool:
            if not self.watch_enabled(session_id) or self._keeper.is_paused(session_id):
                return False
            if self._agent.is_running(session_id):
                return False
            current = self._keeper.record_of(session_id)
            if current is not record:
                return False
            if expected_tip is not None and (current.facts is None or current.facts.tip != expected_tip):
                return False
            return True

        if not still_valid() or not _is_actionable(detail):
            return False
        fingerprint = _watch_fingerprint(detail)
        if self._last_watched.get(session_id) == fingerprint:
            return False
        said = _said_in(detail)
        if record.watch_seen and not (said - set(record.watch_said)) and any(c.state == "pending" for c in detail.checks):
            return False  # Nothing to judge until the checks have said what became of the last try.
        session = await self._agent.db.get_session(session_id)
        if session is None or session.agent_mode in ("ask", "plan") or not still_valid():
            return False
        scrub = await self._project_scrubber(
            session_id, record.folder, record.project, session.workspace_path, session.copy_of
        )
        if scrub is None or not still_valid():
            return False

        failures = ""
        if detail.failed > 0:
            try:
                failures = await host.check_logs(record.folder, detail, account=account)
            except GitProblem as exc:
                logger.info("Check logs not read for %s: %s", session_id, words.clean_error(str(exc), 200))
                failures = "\n".join(
                    f"- {check.name} ({check.conclusion or 'failed'})"
                    for check in detail.checks
                    if check.state == "failed"
                )
            if not still_valid():
                return False
            failures = clean_host_text(scrub(failures))

        thread_notes = []
        for thread in detail.threads:
            if thread.resolved:
                continue
            where = ""
            if thread.path:
                where = f"{thread.path}:{thread.line}" if thread.line else thread.path
            header = ", ".join(part for part in (thread.author, where) if part)
            note = f"- {header}:\n{thread.body}" if header else f"- {thread.body}"
            thread_notes.append(clean_host_text(scrub(note)))

        mark, count = _watch_mark(detail, said, failures)
        is_news = mark not in record.watch_seen or count < record.watch_best
        idle = 0 if is_news else record.watch_idle + 1
        if idle >= IDLE_ROUNDS:
            self._last_watched[session_id] = fingerprint
            record.watch_idle = idle
            if not record.watch_stopped:
                record.watch_stopped = True
                self._keeper.is_news(session_id)
                await self._keeper.save(session_id)
                self._keeper.tell(session_id)
            return False

        await self._keeper.taint(session_id, _pr_taint_source(detail, host.name))
        if not self._keeper.is_tainted(session_id) or not still_valid():
            return False
        if self._last_watched.get(session_id) == fingerprint:
            return False
        prev_rounds = self.watch_rounds(session_id)

        next_round = prev_rounds + 1
        prev_fp = self._last_watched.get(session_id)
        self._last_watched[session_id] = fingerprint
        before = _watch_progress(record)
        self._watch_rounds[session_id] = next_round
        _set_record_watch_rounds(record, next_round)
        record.watch_idle, record.watch_stopped = idle, False
        record.watch_best = count if not record.watch_seen else min(record.watch_best, count)
        record.watch_seen = [*record.watch_seen[-49:], mark]
        record.watch_said = sorted(said | set(record.watch_said))[-500:]
        await self._keeper.save(session_id)

        message = words.pr_watch_message(
            detail.number,
            next_round,
            failures=failures,
            threads=thread_notes or None,
            needs_changes=detail.waits_for == "changes",
            has_clash=detail.waits_for == "clash",
        )
        asked = Asked(do="go_on")
        try:
            with self._keeper.sending(session_id, asked) as send:
                await self._agent.handle_user_message(session_id, message, asked=asked)
        except Exception:
            self._rollback_watch(session_id, record, prev_rounds, prev_fp, before)
            await self._keeper.save(session_id)
            raise
        if not send.started:
            self._rollback_watch(session_id, record, prev_rounds, prev_fp, before)
            await self._keeper.save(session_id)
            return False
        return True

    def _rollback_watch(
        self,
        session_id: str,
        record: WorkRecord,
        prev_rounds: int,
        prev_fp: _WatchFingerprint | None,
        before: tuple[int, bool, int, list[str], list[str]],
    ) -> None:
        record.watch_idle, record.watch_stopped, record.watch_best, record.watch_seen, record.watch_said = before
        self._watch_rounds[session_id] = prev_rounds
        _set_record_watch_rounds(record, prev_rounds)
        if prev_fp is None:
            self._last_watched.pop(session_id, None)
        else:
            self._last_watched[session_id] = prev_fp


async def _fetch_request_commit(path: str, host: Host, found: PullRequestDetail) -> str:
    """Fetches the pull request's exact commit without falling back to local HEAD."""
    server = await git_work._remote_of(path, await git_work.current_branch(path))
    if found.head:
        await git_work.fetch(path, found.head)
    if found.head_sha and await git_work.tip_of(path, found.head_sha) is not None:
        return found.head_sha
    if server and not server.startswith("-") and await git_run.ask(path, "remote", "get-url", server) is not None:
        ref = f"refs/merge-requests/{found.number}/head" if host.kind == "gitlab" else f"refs/pull/{found.number}/head"
        local_ref = f"refs/remotes/{server}/pr/{found.number}"
        try:
            code, _, _ = await git_run.run(
                ["git", *git_work._NO_HOOKS, "fetch", "--quiet", "--", server, f"+{ref}:{local_ref}"],
                path,
                limit=30,
            )
        except GitProblem:
            code = 1
        if found.head_sha and await git_work.tip_of(path, found.head_sha) is not None:
            return found.head_sha
        if code == 0 and not found.head_sha:
            if fetched := await git_work.tip_of(path, local_ref):
                return fetched
    if not found.head_sha and found.head and server:
        if fetched := await git_work.tip_of(path, f"refs/remotes/{server}/{found.head}"):
            return fetched
    raise HostProblem(words.host_request_fetch_failed(host.name, found.number))


async def _cleanup_created_copy(repo: str, folder: str, branch: str | None) -> None:
    try:
        await git_run.ask(repo, "worktree", "remove", "--force", folder)
        if branch and branch.startswith(f"{git_work._BRANCHES}/"):
            await git_run.ask(repo, "branch", "--delete", "--force", branch)
    except GitProblem:
        logger.warning("Could not remove worktree after open_request failure")


def _set_record_watch_rounds(record: WorkRecord, value: int) -> None:
    if "watch_rounds" in type(record).model_fields:
        setattr(record, "watch_rounds", value)


def _watch_progress(record: WorkRecord) -> tuple[int, bool, int, list[str], list[str]]:
    return record.watch_idle, record.watch_stopped, record.watch_best, record.watch_seen, record.watch_said


def _forget_watch(record: WorkRecord) -> None:
    record.watch_idle, record.watch_stopped, record.watch_best = 0, False, 0
    record.watch_seen, record.watch_said = [], []


# What differs from one push to the next without saying anything new: links, commit names, dates and times.
_CHANGES_ANYWAY = re.compile(
    r"https?://\S+|\b(?=[0-9a-f]*\d)[0-9a-f]{7,64}\b|\b\d{4}-\d\d-\d\d(?:[T ][\d:.]+Z?)?|\b\d\d?:\d\d(?::\d\d)?\b"
)
_FAILURE_LINE = re.compile(r"\b(?:FAIL(?:ED|URE)?|ERROR|Error:|[Ff]ailed)\b|[\u2717\u2718\u2716]")


def _plain(text: str) -> str:
    return " ".join(_CHANGES_ANYWAY.sub("", text).split())


def _said_in(detail: PullRequestDetail) -> set[str]:
    """What the open comments say, each thing once. A bot that says the same again, in the same thread
    or in a new one, adds nothing."""
    said = set()
    for thread in detail.threads:
        if thread.resolved:
            continue
        for part in thread.body.split("\n\n"):
            if plain := _plain(part):
                said.add(hashlib.sha256(f"{thread.path}\0{plain}".encode("utf-8", "replace")).hexdigest()[:16])
    return said


def _watch_mark(detail: PullRequestDetail, said: set[str], logs: str) -> tuple[str, int]:
    """What is wrong, and how many things are."""
    failed = sorted((c.workflow, c.name, c.conclusion) for c in detail.checks if c.state == "failed")
    lines = sorted({re.sub(r"\d+", "", _plain(line)) for line in logs.splitlines() if _FAILURE_LINE.search(line)})[:100]
    state = [failed, lines, sorted(said), detail.waits_for if detail.waits_for in ("changes", "clash") else ""]
    mark = hashlib.sha256(json.dumps(state).encode("utf-8", "replace")).hexdigest()[:16]
    return mark, len(failed) + len(said)


def _pr_taint_source(detail: PullRequestDetail, host_name: str) -> str:
    label = "MR" if detail.host == "gitlab" else "PR"
    return f"{host_name} {label} #{detail.number}"


def _watch_fingerprint(detail: PullRequestDetail) -> _WatchFingerprint:
    failed_checks = tuple(
        sorted((check.workflow, check.name, check.conclusion) for check in detail.checks if check.state == "failed")
    )
    unresolved = tuple(
        sorted(
            (
                thread.id,
                thread.at or "",
                hashlib.sha256(thread.body.encode("utf-8")).hexdigest()[:16],
            )
            for thread in detail.threads
            if not thread.resolved
        )
    )
    return detail.head_sha, detail.failed, detail.waits_for, failed_checks, unresolved


def _is_actionable(detail: PullRequestDetail) -> bool:
    return detail.state == "open" and (
        detail.failed > 0 or detail.waits_for in ("changes", "clash") or detail.unresolved_comments > 0
    )


def _said(request: WorkRequest) -> tuple[int, str | None]:
    return request.failed, request.waits_for


def _is_a_persons_turn(request: WorkRequest) -> bool:
    return request.state == "open" and (request.failed > 0 or request.waits_for not in ("checks", "review"))


def _can_be_asked(record: WorkRecord, is_open: bool) -> bool:
    facts, request = record.facts, record.request
    if facts is None or not facts.takes_requests or not facts.is_pushed:
        return False
    if request is not None and request.state != "open":
        return False  # Nothing comes after that.
    # What arrived some other way is only of interest to someone who looks at it.
    return facts.landed.state == "open" or (is_open and request is not None)
