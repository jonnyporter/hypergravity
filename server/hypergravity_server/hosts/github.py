"""GitHub adapter over the `gh` CLI."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from typing import Any, Literal

from .. import git_run, git_work, words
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
    repo_slug,
    run_host,
    slice_page,
)

logger = logging.getLogger(__name__)

_PR_FIELDS = (
    "number,url,title,body,state,isDraft,mergeable,reviewDecision,"
    "statusCheckRollup,headRefName,baseRefName,headRefOid,author,"
    "autoMergeRequest,reviewRequests,reviews,updatedAt"
)
_PR_LIST_FIELDS = (
    "number,url,title,state,isDraft,mergeable,reviewDecision,"
    "statusCheckRollup,headRefName,baseRefName,headRefOid,author,updatedAt"
)
_ISSUE_FIELDS = "number,title,state,labels,url,body,author,updatedAt"
_STATES: dict[str, RequestState] = {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}
_PASSED = {"SUCCESS", "NEUTRAL", "SKIPPED"}
_FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED", "CANCELLED"}
_RUN_ID_RE = re.compile(r"/actions/runs/(\d+)")
_THREADS_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!) {"
    " repository(owner: $owner, name: $name) {"
    " pullRequest(number: $number) {"
    " reviewThreads(first: 100) {"
    " nodes { id isResolved isOutdated path line comments(first: 20) {"
    " nodes { databaseId author { login } body createdAt } } } } } } }"
)
_REPLY_MUTATION = (
    "mutation($threadId: ID!, $body: String!) {"
    " addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $threadId, body: $body}) {"
    " comment { id } } }"
)


def _login(raw: Any) -> str:
    if isinstance(raw, dict):
        return clean_host_text(str(raw.get("login") or raw.get("name") or ""), single_line=True)
    return clean_host_text(str(raw or ""), single_line=True)


def _checks_from_rollup(raw: Any) -> tuple[list[CheckItem], int, bool]:
    """Deduplicates reruns by keeping the latest timestamp per workflow and check name."""
    last: dict[tuple[str, str], tuple[str, CheckItem]] = {}
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        workflow = clean_host_text(str(entry.get("workflowName") or ""), single_line=True)
        name = clean_host_text(str(entry.get("name") or entry.get("context") or ""), single_line=True)
        if not name:
            continue
        at = str(entry.get("startedAt") or entry.get("completedAt") or "")
        conclusion = str(entry.get("conclusion") or entry.get("state") or "").upper()
        state: Literal["passed", "failed", "pending"]
        if conclusion in _PASSED:
            state = "passed"
        elif conclusion in _FAILED:
            state = "failed"
        else:
            state = "pending"
        url = clean_url(entry.get("detailsUrl") or entry.get("targetUrl")) or None
        run_match = _RUN_ID_RE.search(url or "")
        item = CheckItem(
            name=name,
            workflow=workflow,
            state=state,
            conclusion=conclusion.lower(),
            url=url,
            at=at or None,
            run_id=run_match.group(1) if run_match else None,
        )
        key = (workflow, name)
        if key not in last or at >= last[key][0]:
            last[key] = (at, item)
    items = [pair[1] for pair in last.values()]
    failed = sum(item.state == "failed" for item in items)
    pending = any(item.state == "pending" for item in items)
    return items, failed, pending


def _waits_for(answer: dict[str, Any], *, pending: bool) -> WaitsFor | None:
    decision = answer.get("reviewDecision")
    if decision == "CHANGES_REQUESTED":
        return "changes"
    if answer.get("mergeable") == "CONFLICTING":
        return "clash"
    if pending:
        return "checks"
    if answer.get("isDraft"):
        return "draft"
    if decision == "REVIEW_REQUIRED":
        return "review"
    return None


def _reviewers_from(answer: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for entry in answer.get("reviewRequests") or []:
        who = _login(entry)
        if who and who not in names:
            names.append(who)
    for review in answer.get("reviews") or []:
        if isinstance(review, dict):
            who = _login(review.get("author"))
            if who and who not in names:
                names.append(who)
    return names


def read_pull_request(
    answer: dict[str, Any],
    tip: str | None = None,
    *,
    threads: list[ReviewThread] | None = None,
) -> PullRequestDetail | None:
    """Parses `gh pr view --json` output, returning `None` if a closed/merged PR belongs to older work."""
    state = _STATES[answer["state"]]
    head_sha = answer.get("headRefOid")
    if state != "open" and tip is not None and head_sha != tip:
        return None
    checks, failed, pending = _checks_from_rollup(answer.get("statusCheckRollup"))
    mergeable_raw = str(answer.get("mergeable") or "").upper()
    mergeable: Literal["mergeable", "conflicting", "unknown"]
    if mergeable_raw == "MERGEABLE":
        mergeable = "mergeable"
    elif mergeable_raw == "CONFLICTING":
        mergeable = "conflicting"
    else:
        mergeable = "unknown"
    thread_list = threads or []
    unresolved = sum(not thread.resolved for thread in thread_list)
    return PullRequestDetail(
        number=int(answer["number"]),
        url=clean_url(answer["url"]),
        title=clean_host_text(str(answer.get("title") or ""), single_line=True),
        body=clean_host_text(str(answer.get("body") or "")),
        state=state,
        is_draft=bool(answer.get("isDraft")),
        head=clean_host_text(str(answer.get("headRefName") or ""), single_line=True),
        base=clean_host_text(str(answer.get("baseRefName") or ""), single_line=True),
        head_sha=str(head_sha) if head_sha else None,
        author=_login(answer.get("author")),
        failed=failed if state == "open" else 0,
        waits_for=_waits_for(answer, pending=pending) if state == "open" else None,
        unresolved_comments=unresolved,
        checks=checks if state == "open" else [],
        threads=thread_list,
        reviewers=_reviewers_from(answer),
        auto_merge=bool(answer.get("autoMergeRequest")),
        mergeable=mergeable,
        host="github",
        updated_at=answer.get("updatedAt") or None,
    )


def _read_summary(answer: dict[str, Any]) -> PullRequestSummary:
    detail = read_pull_request(answer, tip=None)
    assert detail is not None
    return PullRequestSummary(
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


def _read_issue(answer: dict[str, Any]) -> Issue:
    raw_state = str(answer.get("state") or "OPEN").upper()
    labels = [
        clean_host_text(str(lbl.get("name") if isinstance(lbl, dict) else lbl), single_line=True)
        for lbl in answer.get("labels") or []
    ]
    return Issue(
        number=int(answer["number"]),
        title=clean_host_text(str(answer.get("title") or ""), single_line=True),
        state="closed" if raw_state == "CLOSED" else "open",
        labels=[label for label in labels if label],
        url=clean_url(answer.get("url")),
        body_excerpt=clean_host_text(str(answer.get("body") or ""), limit=BODY_EXCERPT_CHARS),
        author=_login(answer.get("author")),
        updated_at=answer.get("updatedAt") or None,
    )


def _read_threads(payload: dict[str, Any]) -> list[ReviewThread]:
    nodes = (
        (((payload.get("data") or {}).get("repository") or {}).get("pullRequest") or {}).get("reviewThreads") or {}
    ).get("nodes") or []
    threads: list[ReviewThread] = []
    for node in nodes:
        if not isinstance(node, dict) or not node.get("id"):
            continue
        comments = (node.get("comments") or {}).get("nodes") or []
        first = comments[0] if comments and isinstance(comments[0], dict) else {}
        body = "\n\n".join(
            clean_host_text(str(c.get("body") or ""))
            for c in comments
            if isinstance(c, dict) and str(c.get("body") or "").strip()
        )
        raw_line = node.get("line")
        threads.append(
            ReviewThread(
                id=str(node["id"]),
                path=clean_host_text(str(node["path"]), single_line=True) if node.get("path") else None,
                line=int(raw_line) if isinstance(raw_line, int) and not isinstance(raw_line, bool) else None,
                author=_login(first.get("author")),
                body=body,
                resolved=bool(node.get("isResolved")),
                at=first.get("createdAt") or None,
                comment_id=str(first["databaseId"]) if first.get("databaseId") is not None else None,
                outdated=bool(node.get("isOutdated")),
            )
        )
    return threads


class GitHubHost(Host):
    priority = 10
    kind = "github"
    cli = "gh"
    name = "GitHub"
    login_command = "gh auth login"

    async def _auth_status(self, folder: str) -> tuple[bool, int, str | None, list[str]]:
        if not await cli_installed(self.cli):
            return False, 127, None, []
        code, out, err = await git_run.run([self.cli, "auth", "status"], folder, limit=15)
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
            signed_in = (requested in accounts) if accounts else True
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
        code, out, err = await run_host(
            [self.cli, "pr", "view", target, "--json", _PR_FIELDS],
            folder,
            self,
            action=f"read pull request {target}",
            limit=20,
            allow_not_found=True,
        )
        if code != 0:
            return None
        parsed = parse_json(out, self.cli)
        if not isinstance(parsed, dict):
            raise HostProblem(words.host_invalid_reply(self.cli))
        try:
            detail = read_pull_request(parsed, tip)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise HostProblem(words.host_invalid_reply(self.cli)) from exc
        if detail is None or not include_threads or detail.state != "open":
            return detail
        threads = await self._fetch_threads(folder, detail.number)
        detail.threads = threads
        detail.unresolved_comments = sum(not thread.resolved for thread in threads)
        return detail

    async def _fetch_threads(self, folder: str, number: int) -> list[ReviewThread]:
        slug = await repo_slug(folder)
        if not slug or "/" not in slug:
            return []
        owner, name = slug.split("/", 1)
        payload = json.dumps(
            {"query": _THREADS_QUERY, "variables": {"owner": owner, "name": name, "number": number}}
        )
        code, out, err = await git_run.run(
            [self.cli, "api", "graphql", "--input", "-"],
            folder,
            limit=20,
            given=payload,
        )
        if code != 0:
            if is_auth_error(f"{err}\n{out}"):
                raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
            logger.info("GitHub review threads not read for PR %s: %s", number, words.clean_error(err or out, 200))
            return []
        try:
            data = json.loads(out)
        except ValueError:
            return []
        return _read_threads(data) if isinstance(data, dict) else []

    async def check_logs(
        self, folder: str, detail: PullRequestDetail, *, account: str | None = None
    ) -> str:
        await self._check_account(folder, account)
        failed = [check for check in detail.checks if check.state == "failed"]
        if not failed:
            return ""
        chunks: list[str] = []
        seen_runs: set[str] = set()
        per_run = max(500, MAX_LOG_CHARS // max(1, len(failed)))
        for check in failed:
            label = f"{check.workflow} / {check.name}" if check.workflow else check.name
            if check.run_id and check.run_id not in seen_runs:
                seen_runs.add(check.run_id)
                code, out, err = await git_run.run(
                    [self.cli, "run", "view", check.run_id, "--log-failed"],
                    folder,
                    limit=30,
                )
                if code == 0 and out.strip():
                    excerpt = clean_log_tail(out, limit=per_run)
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
            self.cli, "pr", "list", "--state", "open",
            f"--limit={safe_page * safe_size + 1}", "--json", _PR_LIST_FIELDS,
        ]
        if view == "mine":
            argv.append("--author=@me")
        elif view == "review":
            argv.append("--search=review-requested:@me")
        _, out, _ = await run_host(argv, folder, self, action="list pull requests", limit=25)
        parsed = parse_json(out, self.cli)
        if not isinstance(parsed, list):
            raise HostProblem(words.host_invalid_reply(self.cli))
        items: list[PullRequestSummary] = []
        for entry in parsed:
            if not isinstance(entry, dict):
                continue
            try:
                items.append(_read_summary(entry))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        page_items, has_more = slice_page(items, safe_page, safe_size)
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
        argv = [self.cli, "pr", "merge", str(number), "--squash" if squash else "--merge"]
        if head_sha:
            argv.append(f"--match-head-commit={head_sha}")
        await run_host(argv, folder, self, action=f"merge pull request {number}", limit=30)

    async def set_ready(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        await run_host([self.cli, "pr", "ready", str(number)], folder, self, action=f"mark pull request {number} ready")

    async def close_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        await run_host([self.cli, "pr", "close", str(number)], folder, self, action=f"close pull request {number}")

    async def reopen_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        await run_host([self.cli, "pr", "reopen", str(number)], folder, self, action=f"reopen pull request {number}")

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
            argv = [self.cli, "pr", "merge", str(number), "--auto", "--squash" if squash else "--merge"]
            if head_sha:
                argv.append(f"--match-head-commit={head_sha}")
            action = f"enable auto-merge on pull request {number}"
        else:
            argv = [self.cli, "pr", "merge", str(number), "--disable-auto"]
            action = f"disable auto-merge on pull request {number}"
        await run_host(argv, folder, self, action=action)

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
        if clean_thread.isdigit():
            slug = await repo_slug(folder)
            if not slug:
                raise HostProblem(words.HOST_NO_REMOTE)
            payload = json.dumps({"body": clean_body})
            await run_host(
                [self.cli, "api", "-X", "POST", f"repos/{slug}/pulls/{number}/comments/{clean_thread}/replies", "--input", "-"],
                folder,
                self,
                action=f"reply on pull request {number}",
                given=payload,
            )
            return
        payload = json.dumps(
            {"query": _REPLY_MUTATION, "variables": {"threadId": clean_thread, "body": clean_body}}
        )
        await run_host(
            [self.cli, "api", "graphql", "--input", "-"],
            folder,
            self,
            action=f"reply on pull request {number}",
            given=payload,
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
        argv = [self.cli, "pr", "edit", str(number), *[f"--add-reviewer={r}" for r in clean_reviewers]]
        await run_host(argv, folder, self, action=f"update reviewers on pull request {number}")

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
            [self.cli, "pr", "edit", str(number), f"--base={clean_base}"],
            folder,
            self,
            action=f"retarget pull request {number}",
        )

    async def link_pr(self, folder: str, number: int, url: str, *, account: str | None = None) -> None:
        check_number(number, what="issue")
        await self._check_account(folder, account)
        await run_host([self.cli, "issue", "comment", str(number), "--body", url], folder, self, action="link the pull request")  # words: draft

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
            self.cli, "issue", "list", f"--state={state}",
            f"--limit={safe_page * safe_size + 1}", "--json", _ISSUE_FIELDS,
        ]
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
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        page_items, has_more = slice_page(items, safe_page, safe_size)
        return IssuePage(issues=page_items, page=safe_page, has_more=has_more, host=self.kind)

    async def _view_issue(self, folder: str, number: int) -> Issue:
        _, out, _ = await run_host(
            [self.cli, "issue", "view", str(number), "--json", _ISSUE_FIELDS],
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
            self.cli, "issue", "create", f"--title={clean_title}", "--body-file", "-",
            *[f"--label={lbl}" for lbl in clean_labels],
        ]
        _, out, _ = await run_host(argv, folder, self, action="create the issue", given=body, limit=30)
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
                    self.cli, "issue", "edit", str(number),
                    *[f"--add-label={lbl}" for lbl in to_add],
                    *[f"--remove-label={lbl}" for lbl in to_remove],
                ]
                await run_host(argv, folder, self, action=f"update labels on issue {number}")
        if state == "closed":
            await run_host([self.cli, "issue", "close", str(number)], folder, self, action=f"close issue {number}")
        elif state == "open":
            await run_host([self.cli, "issue", "reopen", str(number)], folder, self, action=f"reopen issue {number}")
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
        has_head = await git_work.tip_of(folder, "HEAD") is not None
        if has_head:
            await git_work.hooks_args(folder, git_work.PUSH_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
        target = f"{clean_owner}/{clean_name}" if clean_owner else clean_name
        argv = [
            self.cli, "repo", "create", target, f"--{visibility}",
            "--source=.", "--remote=origin",
        ]
        _, out, _ = await run_host(argv, folder, self, action=f"publish {clean_name}", limit=60)
        if has_head:
            await git_work.push(folder, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
        url = clean_url(next((w for w in out.split() if w.startswith(("https://", "http://"))), ""))
        return PublishedRepo(
            url=url,
            name=target,
            visibility=visibility,
            host=self.kind,
            account=checked_account,
        )


ADAPTER = GitHubHost()
