"""GitLab adapter over the `glab` CLI."""

from __future__ import annotations

import logging
import re
from urllib.parse import urlsplit
from collections.abc import Mapping
from typing import Any, Literal

from .. import git_run, words
from .base import (
    BODY_EXCERPT_CHARS,
    MAX_LOG_CHARS,
    PAGE_SIZE,
    CheckItem,
    Host,
    HostAuthError,
    HostNotFound,
    HostProblem,
    HostStatus,
    Issue,
    IssuePage,
    IssueState,
    PublishedRepo,
    PullRequestDetail,
    PullRequestPage,
    PullRequestSummary,
    RequestState,
    RequestView,
    ReviewThread,
    WaitsFor,
    check_account,
    check_handle,
    check_label,
    check_non_empty,
    check_number,
    check_ref,
    check_repo_name,
    check_thread_id,
    clean_host_text,
    clean_log_tail,
    clean_url,
    cli_installed,
    ensure_clean_history_for_publish,
    extract_number_from_url,
    is_auth_error,
    parse_auth_accounts,
    parse_json,
    refuse_host_secrets,
    run_host,
    slice_page,
)

logger = logging.getLogger(__name__)

_STATES: dict[str, RequestState] = {"opened": "open", "open": "open", "merged": "merged", "closed": "closed"}
_PASSED = {"success", "passed", "skipped"}
_FAILED = {"failed", "canceled", "cancelled"}


def _user(raw: Any) -> str:
    if isinstance(raw, dict):
        return clean_host_text(str(raw.get("username") or raw.get("name") or ""), single_line=True)
    return clean_host_text(str(raw or ""), single_line=True)


def _pipeline_check(pipeline: Any) -> CheckItem | None:
    if not isinstance(pipeline, dict):
        return None
    status = str(pipeline.get("status") or "").lower()
    if not status:
        return None
    state: Literal["passed", "failed", "pending"]
    if status in _PASSED:
        state = "passed"
    elif status in _FAILED:
        state = "failed"
    else:
        state = "pending"
    return CheckItem(
        name="pipeline",
        state=state,
        conclusion=status,
        url=clean_url(pipeline.get("web_url")) or None,
        at=pipeline.get("updated_at") or pipeline.get("created_at") or None,
    )


def _job_checks(jobs: list[dict[str, Any]]) -> list[CheckItem]:
    items: list[CheckItem] = []
    for job in jobs:
        if not isinstance(job, dict) or not job.get("name"):
            continue
        status = str(job.get("status") or "").lower()
        state: Literal["passed", "failed", "pending"]
        if status in _PASSED:
            state = "passed"
        elif status in _FAILED:
            state = "failed"
        else:
            state = "pending"
        items.append(
            CheckItem(
                name=clean_host_text(str(job["name"]), single_line=True),
                workflow=clean_host_text(str(job.get("stage") or ""), single_line=True),
                state=state,
                conclusion=status,
                url=clean_url(job.get("web_url")) or None,
                at=job.get("finished_at") or job.get("started_at") or None,
                run_id=str(job["id"]) if job.get("id") is not None else None,
            )
        )
    return items


def read_merge_request(
    answer: dict[str, Any],
    tip: str | None = None,
    *,
    checks: list[CheckItem] | None = None,
    threads: list[ReviewThread] | None = None,
) -> PullRequestDetail | None:
    raw_state = str(answer.get("state") or "opened").lower()
    state = _STATES.get(raw_state, "open")
    diff_refs = answer.get("diff_refs") if isinstance(answer.get("diff_refs"), dict) else {}
    head_sha = answer.get("sha") or diff_refs.get("head_sha")
    if state != "open" and tip is not None and head_sha != tip:
        return None
    if checks is None:
        pipe = _pipeline_check(answer.get("head_pipeline") or answer.get("pipeline"))
        check_list = [pipe] if pipe is not None else []
    else:
        check_list = checks
    failed = sum(item.state == "failed" for item in check_list)
    pending = any(item.state == "pending" for item in check_list)
    detailed = str(answer.get("detailed_merge_status") or "").lower()
    merge_status = str(answer.get("merge_status") or "").lower()
    has_conflicts = bool(answer.get("has_conflicts")) or detailed == "conflict" or merge_status == "cannot_be_merged"
    is_draft = bool(answer.get("draft") or answer.get("work_in_progress"))
    mergeable: Literal["mergeable", "conflicting", "unknown"]
    if has_conflicts:
        mergeable = "conflicting"
    elif detailed == "mergeable" or merge_status == "can_be_merged":
        mergeable = "mergeable"
    else:
        mergeable = "unknown"
    waits_for: WaitsFor | None = None
    if state == "open":
        if detailed == "requested_changes":
            waits_for = "changes"
        elif has_conflicts:
            waits_for = "clash"
        elif pending or detailed in ("ci_still_running", "ci_must_pass"):
            waits_for = "checks"
        elif is_draft or detailed == "draft_status":
            waits_for = "draft"
        elif detailed == "not_approved":
            waits_for = "review"
    reviewers = [who for who in (_user(r) for r in answer.get("reviewers") or []) if who]
    thread_list = threads or []
    unresolved = sum(not thread.resolved for thread in thread_list)
    return PullRequestDetail(
        number=int(answer.get("iid") or answer.get("number") or 0),
        url=clean_url(answer.get("web_url") or answer.get("url")),
        title=clean_host_text(str(answer.get("title") or ""), single_line=True),
        body=clean_host_text(str(answer.get("description") or "")),
        state=state,
        is_draft=is_draft,
        head=clean_host_text(str(answer.get("source_branch") or ""), single_line=True),
        base=clean_host_text(str(answer.get("target_branch") or ""), single_line=True),
        head_sha=str(head_sha) if head_sha else None,
        author=_user(answer.get("author")),
        failed=failed if state == "open" else 0,
        waits_for=waits_for,
        unresolved_comments=unresolved,
        checks=check_list if state == "open" else [],
        threads=thread_list,
        reviewers=reviewers,
        auto_merge=bool(answer.get("auto_merge_enabled") or answer.get("merge_when_pipeline_succeeds")),
        mergeable=mergeable,
        host="gitlab",
        updated_at=answer.get("updated_at") or None,
    )


def _read_discussions(payload: list[Any]) -> list[ReviewThread]:
    threads: list[ReviewThread] = []
    for disc in payload:
        if not isinstance(disc, dict) or not disc.get("id"):
            continue
        notes = [n for n in disc.get("notes") or [] if isinstance(n, dict) and not n.get("system")]
        if not notes:
            continue
        resolvable = any(n.get("resolvable") for n in notes)
        if not resolvable:
            continue
        first = notes[0]
        pos = first.get("position") if isinstance(first.get("position"), dict) else {}
        raw_line = pos.get("new_line") or pos.get("old_line")
        body = "\n\n".join(clean_host_text(str(n.get("body") or "")) for n in notes if str(n.get("body") or "").strip())
        threads.append(
            ReviewThread(
                id=str(disc["id"]),
                path=clean_host_text(str(pos["new_path"]), single_line=True) if pos.get("new_path") else None,
                line=int(raw_line) if isinstance(raw_line, int) and not isinstance(raw_line, bool) else None,
                author=_user(first.get("author")),
                body=body,
                resolved=all(bool(n.get("resolved")) for n in notes if n.get("resolvable")),
                at=first.get("created_at") or None,
                comment_id=str(first["id"]) if first.get("id") is not None else None,
            )
        )
    return threads


def _read_issue(answer: dict[str, Any]) -> Issue:
    raw_state = str(answer.get("state") or "opened").lower()
    labels = [
        clean_host_text(str(lbl.get("name") if isinstance(lbl, dict) else lbl), single_line=True)
        for lbl in answer.get("labels") or []
    ]
    return Issue(
        number=check_number(int(answer.get("iid") or answer.get("number") or 0), what="issue"),
        title=clean_host_text(str(answer.get("title") or ""), single_line=True),
        state="closed" if raw_state == "closed" else "open",
        labels=[label for label in labels if label],
        url=clean_url(answer.get("web_url") or answer.get("url")),
        body_excerpt=clean_host_text(str(answer.get("description") or ""), limit=BODY_EXCERPT_CHARS),
        author=_user(answer.get("author")),
        updated_at=answer.get("updated_at") or None,
    )


class GitLabHost(Host):
    priority = 20
    kind = "gitlab"
    cli = "glab"
    name = "GitLab"
    login_command = "glab auth login"

    _repo: tuple[str, ...] = ()

    def for_project(self, url: str | None, project: str | None) -> GitLabHost:
        if not project:
            return self
        if not re.fullmatch(r"[\w][\w.-]*(?:/[\w][\w.-]*)+", project):
            raise HostProblem(words.host_missing_field("a GitLab project"))  # words: draft
        base = (url or "https://gitlab.com").rstrip("/")
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?", base):
            raise HostProblem(words.host_missing_field("an HTTPS GitLab address"))  # words: draft
        bound = GitLabHost()
        bound._repo = ("--repo", f"{base}/{project}")
        return bound

    async def _auth_status(self, folder: str) -> tuple[bool, int, str | None, list[str]]:
        if not await cli_installed(self.cli):
            return False, 127, None, []
        flags = ["--hostname", urlsplit(self._repo[1]).netloc] if self._repo else []
        code, out, err = await git_run.run([self.cli, "auth", "status", *flags], folder, limit=15)
        _, active, accounts = parse_auth_accounts(f"{out}\n{err}")
        return True, code, active, accounts

    async def _check_account(self, folder: str, account: str | None) -> str | None:
        requested = check_account(account)
        if requested is None:
            return None
        installed, code, active, _ = await self._auth_status(folder)
        if not installed:
            raise HostProblem(words.host_not_installed(self.name, self.cli))
        if code != 0:
            raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
        if active != requested:
            raise HostAuthError(words.host_account_mismatch(self.name, requested, active, self.login_command))
        return requested

    async def status(self, folder: str, *, account: str | None = None) -> HostStatus:
        installed, code, active, accounts = await self._auth_status(folder)
        if not installed:
            return HostStatus(kind=self.kind, cli=self.cli, installed=False, signed_in=False)
        if code != 0:
            return HostStatus(kind=self.kind, cli=self.cli, installed=True, signed_in=False, accounts=accounts)
        requested = check_account(account)
        if requested is not None:
            signed_in = requested == active
            shown = requested if signed_in else None
            return HostStatus(
                kind=self.kind,
                cli=self.cli,
                installed=True,
                signed_in=signed_in,
                account=shown,
                username=shown,
                accounts=accounts,
            )
        return HostStatus(
            kind=self.kind,
            cli=self.cli,
            installed=True,
            signed_in=True,
            account=active,
            username=active,
            accounts=accounts,
        )

    async def view_request(
        self,
        folder: str,
        ref: str | int,
        *,
        tip: str | None = None,
        account: str | None = None,
        include_threads: bool = False,
    ) -> PullRequestDetail | None:
        await self._check_account(folder, account)
        target = str(check_number(ref)) if isinstance(ref, int) else check_ref(ref)
        code, out, _ = await run_host(
            [self.cli, "mr", "view", target, "--output", "json"],
            folder,
            self,
            action=f"read merge request {target}",
            limit=20,
            allow_not_found=True,
        )
        if code != 0:
            return None
        parsed = parse_json(out, self.cli)
        if not isinstance(parsed, dict):
            raise HostProblem(words.host_invalid_reply(self.cli))
        try:
            detail = read_merge_request(parsed, tip)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise HostProblem(words.host_invalid_reply(self.cli)) from exc
        if detail is None or not include_threads or detail.state != "open":
            return detail
        pipeline = parsed.get("head_pipeline") or parsed.get("pipeline")
        raw_pipe_id = pipeline.get("id") if isinstance(pipeline, dict) else None
        if isinstance(raw_pipe_id, int) and not isinstance(raw_pipe_id, bool):
            jobs = await self._fetch_jobs(folder, raw_pipe_id)
            if jobs:
                detail.checks = jobs
                detail.failed = sum(item.state == "failed" for item in jobs)
        detail.threads = await self._fetch_discussions(folder, detail.number)
        detail.unresolved_comments = sum(not thread.resolved for thread in detail.threads)
        return detail

    async def _fetch_jobs(self, folder: str, pipeline_id: int) -> list[CheckItem]:
        code, out, err = await git_run.run(
            [self.cli, "api", f"projects/:id/pipelines/{pipeline_id}/jobs"],
            folder,
            limit=20,
        )
        if code != 0:
            if is_auth_error(f"{err}\n{out}"):
                raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
            return []
        try:
            data = parse_json(out, self.cli)
        except HostProblem:
            return []
        return _job_checks(data) if isinstance(data, list) else []

    async def _fetch_discussions(self, folder: str, number: int) -> list[ReviewThread]:
        code, out, err = await git_run.run(
            [self.cli, "api", f"projects/:id/merge_requests/{number}/discussions"],
            folder,
            limit=20,
        )
        if code != 0:
            if is_auth_error(f"{err}\n{out}"):
                raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
            logger.info("GitLab discussions not read for MR %s", number)
            return []
        try:
            data = parse_json(out, self.cli)
        except HostProblem:
            return []
        return _read_discussions(data) if isinstance(data, list) else []

    async def check_logs(
        self, folder: str, detail: PullRequestDetail, *, account: str | None = None
    ) -> str:
        await self._check_account(folder, account)
        failed = [check for check in detail.checks if check.state == "failed"]
        if not failed:
            return ""
        chunks: list[str] = []
        per_job = max(500, MAX_LOG_CHARS // max(1, len(failed)))
        for check in failed:
            label = f"{check.workflow} / {check.name}" if check.workflow else check.name
            if check.run_id and check.run_id.isdigit():
                code, out, err = await git_run.run(
                    [self.cli, "api", f"projects/:id/jobs/{check.run_id}/trace"],
                    folder,
                    limit=30,
                )
                if code == 0 and out.strip():
                    excerpt = clean_log_tail(out, limit=per_job)
                    chunks.append(f"- {label} ({check.conclusion or 'failed'}):\n{excerpt}")
                    continue
                if code != 0 and is_auth_error(f"{err}\n{out}"):
                    raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
            chunks.append(f"- {label} ({check.conclusion or 'failed'})")
        return clean_host_text("\n\n".join(chunks), limit=MAX_LOG_CHARS)

    async def list_requests(
        self,
        folder: str,
        *,
        view: RequestView = "open",
        page: int = 1,
        page_size: int = PAGE_SIZE,
        account: str | None = None,
    ) -> PullRequestPage:
        await self._check_account(folder, account)
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        argv = [
            self.cli, "mr", "list", "--output", "json",
            f"--page={safe_page}", f"--per-page={safe_size}",
        ]
        if view == "mine":
            argv.append("--author=@me")
        elif view == "review":
            argv.append("--reviewer=@me")
        _, out, _ = await run_host(argv, folder, self, action="list merge requests", limit=25)
        parsed = parse_json(out, self.cli)
        if not isinstance(parsed, list):
            raise HostProblem(words.host_invalid_reply(self.cli))
        items: list[PullRequestSummary] = []
        for entry in parsed:
            if not isinstance(entry, dict):
                continue
            try:
                detail = read_merge_request(entry, tip=None)
                if detail is None:
                    continue
                items.append(
                    PullRequestSummary(
                        number=detail.number,
                        url=detail.url,
                        title=detail.title,
                        state=detail.state,
                        is_draft=detail.is_draft,
                        head=detail.head,
                        base=detail.base,
                        head_sha=detail.head_sha,
                        author=detail.author,
                        failed=detail.failed,
                        waits_for=detail.waits_for,
                        unresolved_comments=detail.unresolved_comments,
                        updated_at=detail.updated_at,
                    )
                )
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        if len(items) > safe_size:
            page_items, has_more = slice_page(items, safe_page, safe_size, offset_applied=False)
        else:
            page_items, has_more = items, len(parsed) >= safe_size
        return PullRequestPage(requests=page_items, page=safe_page, has_more=has_more, host=self.kind)

    async def merge_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        squash: bool = False,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        argv = [self.cli, "mr", "merge", str(number), "--yes"]
        if squash:
            argv.append("--squash")
        if head_sha:
            argv.append(f"--sha={head_sha}")
        await run_host(argv, folder, self, action=f"merge merge request {number}", limit=30)

    async def set_ready(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        await run_host([self.cli, "mr", "update", str(number), "--ready"], folder, self, action=f"mark merge request {number} ready")

    async def close_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        await run_host([self.cli, "mr", "close", str(number)], folder, self, action=f"close merge request {number}")

    async def reopen_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        await run_host([self.cli, "mr", "reopen", str(number)], folder, self, action=f"reopen merge request {number}")

    async def set_auto_merge(
        self,
        folder: str,
        number: int,
        enabled: bool,
        *,
        head_sha: str | None = None,
        squash: bool = False,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        if enabled:
            argv = [self.cli, "mr", "merge", str(number), "--auto-merge", "--yes"]
            if squash:
                argv.append("--squash")
            if head_sha:
                argv.append(f"--sha={head_sha}")
            await run_host(argv, folder, self, action=f"enable auto-merge on merge request {number}")
        else:
            await run_host(
                [self.cli, "api", "-X", "POST", f"projects/:id/merge_requests/{number}/cancel_merge_when_pipeline_succeeds"],
                folder,
                self,
                action=f"disable auto-merge on merge request {number}",
            )

    async def reply_to_thread(
        self,
        folder: str,
        number: int,
        thread_id: str,
        body: str,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        clean_thread = check_thread_id(thread_id)
        clean_body = check_non_empty(body, what="a reply")
        refuse_host_secrets(clean_body, what="pull request", where="reply")
        await self.require_head(folder, number, head_sha, account=account)
        await run_host(
            [
                self.cli, "api", "-X", "POST",
                f"projects/:id/merge_requests/{number}/discussions/{clean_thread}/notes",
                "-f", f"body={clean_body}",
            ],
            folder,
            self,
            action=f"reply on merge request {number}",
        )

    async def set_reviewers(
        self,
        folder: str,
        number: int,
        reviewers: list[str],
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        clean_reviewers = list(dict.fromkeys(check_handle(r) for r in reviewers if r.strip()))
        if not clean_reviewers:
            raise HostProblem(words.host_missing_field("at least 1 reviewer"))
        await self.require_head(folder, number, head_sha, account=account)
        await run_host(
            [self.cli, "mr", "update", str(number), f"--reviewer={','.join(clean_reviewers)}"],
            folder,
            self,
            action=f"update reviewers on merge request {number}",
        )

    async def update_base(
        self,
        folder: str,
        number: int,
        base: str,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        clean_base = check_ref(base, what="target branch")
        await self.require_head(folder, number, head_sha, account=account)
        await run_host(
            [self.cli, "mr", "update", str(number), f"--target-branch={clean_base}"],
            folder,
            self,
            action=f"retarget merge request {number}",
        )

    async def link_pr(self, folder: str, number: int, url: str, *, account: str | None = None) -> None:
        check_number(number, what="issue")
        await self._check_account(folder, account)
        await run_host([self.cli, "issue", "note", *self._repo, str(number), "--message", url], folder, self, action="link the pull request")  # words: draft

    async def list_issues(
        self,
        folder: str,
        *,
        query: str = "",
        state: IssueState = "open",
        page: int = 1,
        page_size: int = PAGE_SIZE,
        account: str | None = None,
    ) -> IssuePage:
        await self._check_account(folder, account)
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        argv = [
            self.cli, "issue", "list", *self._repo, "--output", "json",
            f"--page={safe_page}", f"--per-page={safe_size}",
        ]
        if state == "closed":
            argv.append("--closed")
        elif state == "all":
            argv.append("--all")
        if cleaned_query := query.strip():
            argv.append(f"--search={cleaned_query}")
        _, out, _ = await run_host(argv, folder, self, action="list issues", limit=25)
        parsed = parse_json(out, self.cli)
        if not isinstance(parsed, list):
            raise HostProblem(words.host_invalid_reply(self.cli))
        items: list[Issue] = []
        for entry in parsed:
            if not isinstance(entry, dict):
                continue
            try:
                items.append(_read_issue(entry))
            except (KeyError, TypeError, ValueError, AttributeError, HostProblem):
                continue
        if len(items) > safe_size:
            page_items, has_more = slice_page(items, safe_page, safe_size, offset_applied=False)
        else:
            page_items, has_more = items, len(parsed) >= safe_size
        return IssuePage(issues=page_items, page=safe_page, has_more=has_more, host=self.kind)

    async def _view_issue(self, folder: str, number: int) -> Issue:
        _, out, _ = await run_host(
            [self.cli, "issue", "view", *self._repo, str(number), "--output", "json"],
            folder,
            self,
            action=f"read issue {number}",
        )
        parsed = parse_json(out, self.cli)
        if not isinstance(parsed, dict):
            raise HostProblem(words.host_invalid_reply(self.cli))
        try:
            return _read_issue(parsed)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise HostProblem(words.host_invalid_reply(self.cli)) from exc

    async def create_issue(
        self,
        folder: str,
        title: str,
        body: str = "",
        *,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue:
        clean_title = check_non_empty(title, what="an issue title")
        clean_labels = [check_label(lbl) for lbl in (labels or [])]
        refuse_host_secrets(clean_title, what="issue", where="title")
        refuse_host_secrets(body, what="issue", where="body")
        await self._check_account(folder, account)
        argv = [
            self.cli, "issue", "create", *self._repo, f"--title={clean_title}",
            f"--description={body}", "--yes",
            *[f"--label={lbl}" for lbl in clean_labels],
        ]
        _, out, _ = await run_host(argv, folder, self, action="create the issue", limit=30)
        number = extract_number_from_url(out)
        if number is None:
            raise HostProblem(words.host_invalid_reply(self.cli))
        try:
            return await self._view_issue(folder, number)
        except HostNotFound:
            return Issue(
                number=number,
                title=clean_host_text(clean_title, single_line=True),
                state="open",
                labels=clean_labels,
                url=clean_url(next((w for w in out.split() if w.startswith(("https://", "http://"))), "")),
                body_excerpt=clean_host_text(body, limit=BODY_EXCERPT_CHARS),
            )

    async def update_issue(
        self,
        folder: str,
        number: int,
        *,
        state: Literal["open", "closed"] | None = None,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue:
        check_number(number, what="issue")
        if state is None and labels is None:
            raise HostProblem(words.host_missing_field("a state or label update"))
        await self._check_account(folder, account)
        if labels is not None:
            clean_labels = list(dict.fromkeys(check_label(lbl) for lbl in labels))
            current = await self._view_issue(folder, number)
            to_add = [lbl for lbl in clean_labels if lbl not in current.labels]
            to_remove = [lbl for lbl in current.labels if lbl not in clean_labels]
            if to_add or to_remove:
                argv = [
                    self.cli, "issue", "update", *self._repo, str(number),
                    *[f"--label={lbl}" for lbl in to_add],
                    *[f"--unlabel={lbl}" for lbl in to_remove],
                ]
                await run_host(argv, folder, self, action=f"update labels on issue {number}")
        if state == "closed":
            await run_host([self.cli, "issue", "close", *self._repo, str(number)], folder, self, action=f"close issue {number}")
        elif state == "open":
            await run_host([self.cli, "issue", "reopen", *self._repo, str(number)], folder, self, action=f"reopen issue {number}")
        return await self._view_issue(folder, number)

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
    ) -> PublishedRepo:
        clean_name = check_repo_name(name)
        clean_owner = check_account(owner)
        checked_account = await self._check_account(folder, account)
        await ensure_clean_history_for_publish(folder)
        target = f"{clean_owner}/{clean_name}" if clean_owner else clean_name
        _, out, _ = await run_host(
            [self.cli, "repo", "create", target, f"--{visibility}"],
            folder,
            self,
            action=f"publish {clean_name}",
            limit=60,
        )
        url = clean_url(next((w for w in out.split() if w.startswith(("https://", "http://"))), ""))
        return PublishedRepo(
            url=url,
            name=target,
            visibility=visibility,
            host=self.kind,
            account=checked_account,
        )


ADAPTER = GitLabHost()
