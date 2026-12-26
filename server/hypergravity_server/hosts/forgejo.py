"""Forgejo and Gitea adapter over the `tea` CLI."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

from .. import git_run, words
from .base import (
    BODY_EXCERPT_CHARS,
    MAX_LOG_CHARS,
    PAGE_SIZE,
    CheckItem,
    Host,
    HostAuthError,
    HostConflict,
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
    clean_url,
    cli_installed,
    ensure_clean_history_for_publish,
    extract_number_from_url,
    is_auth_error,
    parse_json,
    refuse_host_secrets,
    repo_slug,
    run_host,
    slice_page,
)

logger = logging.getLogger(__name__)

_DRAFT_PREFIX_RE = re.compile(r"^(?:WIP|DRAFT)\s*:\s*", re.IGNORECASE)
_PASSED = {"success", "succeeded", "passed", "skipped"}
_FAILED = {"failure", "failed", "error"}
_MAX_FILTER_PAGES = 10


@dataclass(frozen=True)
class _LoginEntry:
    name: str
    user: str
    active: bool


def _user(raw: Any) -> str:
    if isinstance(raw, dict):
        return clean_host_text(str(raw.get("login") or raw.get("username") or raw.get("name") or ""), single_line=True)
    return clean_host_text(str(raw or ""), single_line=True)


def _branch_name(raw: Any) -> str:
    if isinstance(raw, dict):
        return str(raw.get("ref") or raw.get("label") or raw.get("name") or "")
    return str(raw or "")


def _matches_branch(raw_head: Any, branch: str) -> bool:
    name = _branch_name(raw_head)
    return name == branch or name.endswith(f":{branch}")


def _checks_from_item(answer: dict[str, Any]) -> list[CheckItem]:
    raw_checks = answer.get("checks") or answer.get("statuses") or []
    items: list[CheckItem] = []
    for entry in raw_checks:
        if not isinstance(entry, dict):
            continue
        name = clean_host_text(str(entry.get("context") or entry.get("name") or ""), single_line=True)
        if not name:
            continue
        status = str(entry.get("state") or entry.get("status") or "").lower()
        state: Literal["passed", "failed", "pending"]
        if status in _PASSED:
            state = "passed"
        elif status in _FAILED:
            state = "failed"
        else:
            state = "pending"
        items.append(
            CheckItem(
                name=name,
                state=state,
                conclusion=status,
                url=clean_url(entry.get("target_url") or entry.get("url")) or None,
                details=clean_host_text(str(entry.get("description") or "")),
            )
        )
    return items


def read_pull_request(
    answer: dict[str, Any],
    tip: str | None = None,
    *,
    threads: list[ReviewThread] | None = None,
) -> PullRequestDetail | None:
    raw_state = str(answer.get("state") or "open").lower()
    if answer.get("merged") or answer.get("merged_at"):
        state: RequestState = "merged"
    elif raw_state == "closed":
        state = "closed"
    else:
        state = "open"
    head_obj = answer.get("head") if isinstance(answer.get("head"), dict) else {}
    head_sha = answer.get("head_sha") or head_obj.get("sha")
    if state != "open" and tip is not None and head_sha != tip:
        return None
    title = clean_host_text(str(answer.get("title") or ""), single_line=True)
    is_draft = bool(answer.get("draft")) or bool(_DRAFT_PREFIX_RE.match(title))
    checks = _checks_from_item(answer)
    failed = sum(item.state == "failed" for item in checks)
    pending = any(item.state == "pending" for item in checks)
    mergeable_flag = answer.get("mergeable")
    mergeable: Literal["mergeable", "conflicting", "unknown"]
    if mergeable_flag is True:
        mergeable = "mergeable"
    elif mergeable_flag is False:
        mergeable = "conflicting"
    else:
        mergeable = "unknown"
    waits_for: WaitsFor | None = None
    if state == "open":
        if mergeable == "conflicting":
            waits_for = "clash"
        elif pending:
            waits_for = "checks"
        elif is_draft:
            waits_for = "draft"
    thread_list = threads or []
    unresolved = sum(not thread.resolved for thread in thread_list)
    reviewers = [who for who in (_user(r) for r in answer.get("requested_reviewers") or []) if who]
    return PullRequestDetail(
        number=int(answer.get("index") or answer.get("number") or 0),
        url=clean_url(answer.get("url") or answer.get("html_url")),
        title=title,
        body=clean_host_text(str(answer.get("body") or answer.get("description") or "")),
        state=state,
        is_draft=is_draft,
        head=clean_host_text(_branch_name(answer.get("head")), single_line=True),
        base=clean_host_text(_branch_name(answer.get("base")), single_line=True),
        head_sha=str(head_sha) if head_sha else None,
        author=_user(answer.get("user") or answer.get("author")),
        failed=failed if state == "open" else 0,
        waits_for=waits_for,
        unresolved_comments=unresolved,
        checks=checks if state == "open" else [],
        threads=thread_list,
        reviewers=reviewers,
        auto_merge=False,
        mergeable=mergeable,
        host="forgejo",
        updated_at=answer.get("updated_at") or None,
    )


def _read_comments(payload: list[Any]) -> list[ReviewThread]:
    threads: list[ReviewThread] = []
    for entry in payload:
        if not isinstance(entry, dict) or entry.get("id") is None:
            continue
        raw_line = entry.get("line") or entry.get("position")
        threads.append(
            ReviewThread(
                id=str(entry["id"]),
                path=clean_host_text(str(entry["path"]), single_line=True) if entry.get("path") else None,
                line=int(raw_line) if isinstance(raw_line, int) and not isinstance(raw_line, bool) else None,
                author=_user(entry.get("user") or entry.get("author")),
                body=clean_host_text(str(entry.get("body") or "")),
                resolved=bool(entry.get("resolved")),
                at=entry.get("created_at") or None,
                comment_id=str(entry["id"]),
            )
        )
    return threads


def _read_issue(answer: dict[str, Any]) -> Issue:
    raw_state = str(answer.get("state") or "open").lower()
    labels = [
        clean_host_text(str(lbl.get("name") if isinstance(lbl, dict) else lbl), single_line=True)
        for lbl in answer.get("labels") or []
    ]
    return Issue(
        number=int(answer.get("index") or answer.get("number") or 0),
        title=clean_host_text(str(answer.get("title") or ""), single_line=True),
        state="closed" if raw_state == "closed" else "open",
        labels=[label for label in labels if label],
        url=clean_url(answer.get("url") or answer.get("html_url")),
        body_excerpt=clean_host_text(str(answer.get("body") or ""), limit=BODY_EXCERPT_CHARS),
        author=_user(answer.get("user") or answer.get("author")),
        updated_at=answer.get("updated_at") or None,
    )


def _login_args(login_name: str | None) -> list[str]:
    cleaned = check_account(login_name)
    return [f"--login={cleaned}"] if cleaned else []


def _to_summary(detail: PullRequestDetail) -> PullRequestSummary:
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


def _owner_repo_from_url(url: str) -> str | None:
    if not url:
        return None
    parts = [part for part in urlparse(url).path.strip("/").split("/") if part]
    if len(parts) >= 2:
        return f"{parts[-2]}/{parts[-1].removesuffix('.git')}"
    return None


class ForgejoHost(Host):
    priority = 30
    kind = "forgejo"
    cli = "tea"
    name = "Forgejo"
    login_command = "tea login add"

    async def _login_entries(self, folder: str) -> tuple[bool, list[_LoginEntry], _LoginEntry | None]:
        if not await cli_installed(self.cli):
            return False, [], None
        code, out, _ = await git_run.run([self.cli, "login", "list", "--output", "json"], folder, limit=15)
        if code != 0:
            return True, [], None
        try:
            parsed = json.loads(out)
        except ValueError:
            return True, [], None
        entries: list[_LoginEntry] = []
        active: _LoginEntry | None = None
        if isinstance(parsed, list):
            for raw in parsed:
                if not isinstance(raw, dict):
                    continue
                user = str(raw.get("user") or "").strip()
                name = str(raw.get("name") or user).strip()
                if not name:
                    continue
                is_active = bool(raw.get("default") or raw.get("active"))
                entry = _LoginEntry(name=name, user=user, active=is_active)
                if all(existing.name != name for existing in entries):
                    entries.append(entry)
                if is_active or active is None:
                    active = entry
        return True, entries, active

    async def _resolve_login(self, folder: str, account: str | None) -> _LoginEntry:
        installed, entries, active = await self._login_entries(folder)
        if not installed:
            raise HostProblem(words.host_not_installed(self.name, self.cli))
        requested = check_account(account)
        if requested is not None:
            found = next((entry for entry in entries if entry.name == requested), None)
            if found is None:
                if not entries:
                    raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
                raise HostAuthError(
                    words.host_account_mismatch(
                        self.name, requested, active.name if active is not None else None, self.login_command
                    )
                )
            return found
        if active is None:
            raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
        return active

    async def _optional_login_args(self, folder: str, account: str | None) -> list[str]:
        if check_account(account) is None:
            return []
        entry = await self._resolve_login(folder, account)
        return _login_args(entry.name)

    async def status(self, folder: str, *, account: str | None = None) -> HostStatus:
        installed, entries, active = await self._login_entries(folder)
        if not installed:
            return HostStatus(kind=self.kind, cli=self.cli, installed=False, signed_in=False)
        names = [entry.name for entry in entries]
        requested = check_account(account)
        if requested is not None:
            chosen = next((entry for entry in entries if entry.name == requested), None)
        else:
            chosen = active
        if chosen is None:
            return HostStatus(kind=self.kind, cli=self.cli, installed=True, signed_in=False, accounts=names)
        return HostStatus(
            kind=self.kind,
            cli=self.cli,
            installed=True,
            signed_in=True,
            account=chosen.name,
            username=chosen.user or None,
            accounts=names,
        )

    async def _find_by_branch(
        self, folder: str, branch: str, login: list[str]
    ) -> dict[str, Any] | None:
        # Check open pull requests across pages before closed ones so an open PR wins over an older closed PR.
        for state in ("open", "closed"):
            for host_page in range(1, _MAX_FILTER_PAGES + 1):
                code, out, _ = await run_host(
                    [
                        self.cli, "pulls", "list", "--state", state, "--output", "json",
                        f"--page={host_page}", f"--limit={PAGE_SIZE}", *login,
                    ],
                    folder,
                    self,
                    action=f"read pull request for {branch}",
                    limit=20,
                    allow_not_found=True,
                )
                if code != 0:
                    return None
                parsed = parse_json(out, self.cli)
                if not isinstance(parsed, list):
                    raise HostProblem(words.host_invalid_reply(self.cli))
                match = next(
                    (item for item in parsed if isinstance(item, dict) and _matches_branch(item.get("head"), branch)),
                    None,
                )
                if match is not None:
                    return match
                if len(parsed) < PAGE_SIZE:
                    break
        return None

    async def view_request(
        self,
        folder: str,
        ref: str | int,
        *,
        tip: str | None = None,
        account: str | None = None,
        include_threads: bool = False,
    ) -> PullRequestDetail | None:
        login = await self._optional_login_args(folder, account)
        if isinstance(ref, int) or str(ref).isdigit():
            number = check_number(int(ref))
            code, out, _ = await run_host(
                [self.cli, "pulls", str(number), "--output", "json", *login],
                folder,
                self,
                action=f"read pull request {number}",
                limit=20,
                allow_not_found=True,
            )
            if code != 0:
                return None
            parsed = parse_json(out, self.cli)
            match: dict[str, Any] | None = None
            if isinstance(parsed, dict):
                match = parsed
            elif isinstance(parsed, list):
                match = next(
                    (
                        item
                        for item in parsed
                        if isinstance(item, dict) and int(item.get("index") or item.get("number") or 0) == number
                    ),
                    None,
                )
            if match is None:
                return None
        else:
            branch = check_ref(str(ref))
            match = await self._find_by_branch(folder, branch, login)
            if match is None:
                return None
        try:
            detail = read_pull_request(match, tip)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise HostProblem(words.host_invalid_reply(self.cli)) from exc
        if detail is None or not include_threads or detail.state != "open":
            return detail
        detail.threads = await self._fetch_comments(folder, detail.number, login)
        detail.unresolved_comments = sum(not thread.resolved for thread in detail.threads)
        return detail

    async def _fetch_comments(self, folder: str, number: int, login: list[str]) -> list[ReviewThread]:
        slug = await repo_slug(folder)
        if not slug:
            return []
        code, out, err = await git_run.run(
            [self.cli, "api", f"repos/{slug}/issues/{number}/comments", *login],
            folder,
            limit=20,
        )
        if code != 0:
            if is_auth_error(f"{err}\n{out}"):
                raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
            logger.info("Forgejo comments not read for PR %s: %s", number, words.clean_error(err or out, 200))
            return []
        try:
            data = json.loads(out)
        except ValueError:
            return []
        return _read_comments(data) if isinstance(data, list) else []

    async def check_logs(
        self, folder: str, detail: PullRequestDetail, *, account: str | None = None
    ) -> str:
        await self._optional_login_args(folder, account)
        failed = [check for check in detail.checks if check.state == "failed"]
        if not failed:
            return ""
        lines = [
            f"- {check.name} ({check.conclusion or 'failed'})" + (f": {check.details}" if check.details else "")
            for check in failed
        ]
        return clean_host_text("\n".join(lines), limit=MAX_LOG_CHARS)

    async def list_requests(
        self,
        folder: str,
        *,
        view: RequestView = "open",
        page: int = 1,
        page_size: int = PAGE_SIZE,
        account: str | None = None,
    ) -> PullRequestPage:
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        me: str | None = None
        if view in ("mine", "review"):
            login_entry = await self._resolve_login(folder, account)
            if not login_entry.user:
                raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
            me = login_entry.user
            login = _login_args(login_entry.name)
        else:
            login = await self._optional_login_args(folder, account)

        if me is None:
            argv = [
                self.cli, "pulls", "list", "--state", "open", "--output", "json",
                f"--page={safe_page}", f"--limit={safe_size}", *login,
            ]
            _, out, _ = await run_host(argv, folder, self, action="list pull requests", limit=25)
            parsed = parse_json(out, self.cli)
            if not isinstance(parsed, list):
                raise HostProblem(words.host_invalid_reply(self.cli))
            items: list[PullRequestSummary] = []
            for entry in parsed:
                if not isinstance(entry, dict):
                    continue
                try:
                    detail = read_pull_request(entry, tip=None)
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
                if detail is not None:
                    items.append(_to_summary(detail))
            if len(items) > safe_size:
                page_items, has_more = slice_page(items, safe_page, safe_size, offset_applied=False)
            else:
                page_items, has_more = items, len(parsed) >= safe_size
            return PullRequestPage(requests=page_items, page=safe_page, has_more=has_more, host=self.kind)

        needed = safe_page * safe_size + 1
        matched: list[PullRequestSummary] = []
        last_full = False
        host_page = 0
        while host_page < _MAX_FILTER_PAGES and len(matched) < needed:
            host_page += 1
            argv = [
                self.cli, "pulls", "list", "--state", "open", "--output", "json",
                f"--page={host_page}", f"--limit={safe_size}", *login,
            ]
            _, out, _ = await run_host(argv, folder, self, action="list pull requests", limit=25)
            parsed = parse_json(out, self.cli)
            if not isinstance(parsed, list):
                raise HostProblem(words.host_invalid_reply(self.cli))
            for entry in parsed:
                if not isinstance(entry, dict):
                    continue
                try:
                    detail = read_pull_request(entry, tip=None)
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
                if detail is None:
                    continue
                if view == "mine" and detail.author != me:
                    continue
                if view == "review" and me not in detail.reviewers:
                    continue
                matched.append(_to_summary(detail))
            last_full = len(parsed) >= safe_size
            if not last_full:
                break
        page_items, has_more = slice_page(matched, safe_page, safe_size, offset_applied=False)
        if not has_more and host_page >= _MAX_FILTER_PAGES and last_full:
            has_more = True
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
        login = await self._optional_login_args(folder, account)
        if head_sha:
            slug = await repo_slug(folder)
            if not slug:
                raise HostProblem(words.HOST_NO_REMOTE)
            payload = json.dumps({"Do": "squash" if squash else "merge", "head_commit_id": head_sha})
            try:
                await run_host(
                    [self.cli, "api", "-X", "POST", f"repos/{slug}/pulls/{number}/merge", "--input", "-", *login],
                    folder,
                    self,
                    action=f"merge pull request {number}",
                    limit=30,
                    given=payload,
                )
            except HostAuthError:
                raise
            except HostProblem as exc:
                low = str(exc).lower()
                if "409" in low or "head_commit_id" in low or "head commit" in low or "does not match" in low:
                    raise HostConflict(words.host_head_moved(number)) from exc
                raise
            return
        argv = [
            self.cli, "pulls", "merge", "--style", "squash" if squash else "merge",
            *login, str(number),
        ]
        await run_host(argv, folder, self, action=f"merge pull request {number}", limit=30)

    async def set_ready(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        current = await self.require_head(folder, number, head_sha, account=account)
        if not current.is_draft:
            return
        login = await self._optional_login_args(folder, account)
        if _DRAFT_PREFIX_RE.match(current.title):
            stripped = _DRAFT_PREFIX_RE.sub("", current.title).strip()
            if stripped and stripped != current.title:
                await run_host(
                    [self.cli, "pulls", "edit", str(number), f"--title={stripped}", *login],
                    folder,
                    self,
                    action=f"mark pull request {number} ready",
                )
                return
        slug = await repo_slug(folder)
        if not slug:
            raise HostNotSupported(words.host_ready_unsupported(self.name, self.cli))
        payload = json.dumps({"draft": False})
        try:
            _, out, _ = await run_host(
                [self.cli, "api", "-X", "PATCH", f"repos/{slug}/pulls/{number}", "--input", "-", *login],
                folder,
                self,
                action=f"mark pull request {number} ready",
                given=payload,
            )
        except HostAuthError:
            raise
        except HostProblem as exc:
            raise HostNotSupported(words.host_ready_unsupported(self.name, self.cli)) from exc
        try:
            parsed = json.loads(out)
        except ValueError as exc:
            raise HostNotSupported(words.host_ready_unsupported(self.name, self.cli)) from exc
        if not isinstance(parsed, dict) or parsed.get("draft") is True:
            raise HostNotSupported(words.host_ready_unsupported(self.name, self.cli))

    async def close_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        login = await self._optional_login_args(folder, account)
        await run_host(
            [self.cli, "pulls", "close", str(number), *login],
            folder,
            self,
            action=f"close pull request {number}",
        )

    async def reopen_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        login = await self._optional_login_args(folder, account)
        await run_host(
            [self.cli, "pulls", "reopen", str(number), *login],
            folder,
            self,
            action=f"reopen pull request {number}",
        )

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
        raise HostNotSupported(words.host_auto_merge_unsupported(self.name, self.cli))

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
        check_thread_id(thread_id)
        clean_body = check_non_empty(body, what="a reply")
        refuse_host_secrets(clean_body, what="pull request", where="reply")
        await self.require_head(folder, number, head_sha, account=account)
        raise HostNotSupported(words.host_reply_unsupported(self.name, self.cli))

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
        login = await self._optional_login_args(folder, account)
        slug = await repo_slug(folder)
        if not slug:
            raise HostProblem(words.HOST_NO_REMOTE)
        payload = json.dumps({"reviewers": clean_reviewers})
        await run_host(
            [self.cli, "api", "-X", "POST", f"repos/{slug}/pulls/{number}/requested_reviewers", "--input", "-", *login],
            folder,
            self,
            action=f"update reviewers on pull request {number}",
            given=payload,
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
        login = await self._optional_login_args(folder, account)
        slug = await repo_slug(folder)
        if not slug:
            raise HostProblem(words.HOST_NO_REMOTE)
        payload = json.dumps({"base": clean_base})
        await run_host(
            [self.cli, "api", "-X", "PATCH", f"repos/{slug}/pulls/{number}", "--input", "-", *login],
            folder,
            self,
            action=f"retarget pull request {number}",
            given=payload,
        )

    async def link_pr(self, folder: str, number: int, url: str, *, account: str | None = None) -> None:
        check_number(number, what="issue")
        login = await self._optional_login_args(folder, account)
        await run_host([self.cli, "comment", str(number), url, *login], folder, self, action="link the pull request")  # words: draft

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
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        login = await self._optional_login_args(folder, account)
        needle = query.strip().lower()
        if not needle:
            argv = [
                self.cli, "issues", "list", f"--state={state}", "--output", "json",
                f"--page={safe_page}", f"--limit={safe_size}", *login,
            ]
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
            if len(items) > safe_size:
                page_items, has_more = slice_page(items, safe_page, safe_size, offset_applied=False)
            else:
                page_items, has_more = items, len(parsed) >= safe_size
            return IssuePage(issues=page_items, page=safe_page, has_more=has_more, host=self.kind)

        needed = safe_page * safe_size + 1
        matched: list[Issue] = []
        last_full = False
        host_page = 0
        while host_page < _MAX_FILTER_PAGES and len(matched) < needed:
            host_page += 1
            argv = [
                self.cli, "issues", "list", f"--state={state}", "--output", "json",
                f"--page={host_page}", f"--limit={safe_size}", *login,
            ]
            _, out, _ = await run_host(argv, folder, self, action="list issues", limit=25)
            parsed = parse_json(out, self.cli)
            if not isinstance(parsed, list):
                raise HostProblem(words.host_invalid_reply(self.cli))
            for entry in parsed:
                if not isinstance(entry, dict):
                    continue
                try:
                    issue = _read_issue(entry)
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
                raw_body = clean_host_text(str(entry.get("body") or "")).lower()
                if needle not in issue.title.lower() and needle not in raw_body:
                    continue
                matched.append(issue)
            last_full = len(parsed) >= safe_size
            if not last_full:
                break
        page_items, has_more = slice_page(matched, safe_page, safe_size, offset_applied=False)
        if not has_more and host_page >= _MAX_FILTER_PAGES and last_full:
            has_more = True
        return IssuePage(issues=page_items, page=safe_page, has_more=has_more, host=self.kind)

    async def _view_issue(self, folder: str, number: int, login: list[str]) -> Issue:
        _, out, _ = await run_host(
            [self.cli, "issues", str(number), "--output", "json", *login],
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
        login = await self._optional_login_args(folder, account)
        argv = [
            self.cli, "issues", "create", f"--title={clean_title}", f"--description={body}",
            *([f"--labels={','.join(clean_labels)}"] if clean_labels else []), *login,
        ]
        _, out, _ = await run_host(argv, folder, self, action="create the issue", limit=30)
        number = extract_number_from_url(out)
        if number is None:
            raise HostProblem(words.host_invalid_reply(self.cli))
        try:
            return await self._view_issue(folder, number, login)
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
        login = await self._optional_login_args(folder, account)
        if labels is not None:
            clean_labels = list(dict.fromkeys(check_label(lbl) for lbl in labels))
            await run_host(
                [self.cli, "issues", "edit", str(number), f"--labels={','.join(clean_labels)}", *login],
                folder,
                self,
                action=f"update labels on issue {number}",
            )
        if state == "closed":
            await run_host([self.cli, "issues", "close", str(number), *login], folder, self, action=f"close issue {number}")
        elif state == "open":
            await run_host([self.cli, "issues", "reopen", str(number), *login], folder, self, action=f"reopen issue {number}")
        return await self._view_issue(folder, number, login)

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
        checked_account: str | None = None
        fallback_owner = clean_owner
        if check_account(account) is not None:
            login_entry = await self._resolve_login(folder, account)
            checked_account = login_entry.name
            if not fallback_owner:
                fallback_owner = login_entry.user or None
            login = _login_args(login_entry.name)
        else:
            login = []
        await ensure_clean_history_for_publish(folder)
        argv = [
            self.cli, "repos", "create", f"--name={clean_name}",
            f"--private={'true' if visibility == 'private' else 'false'}",
            *login,
        ]
        _, out, _ = await run_host(argv, folder, self, action=f"publish {clean_name}", limit=60)
        url = clean_url(next((w for w in out.split() if w.startswith(("https://", "http://"))), ""))
        target = _owner_repo_from_url(url) or (f"{fallback_owner}/{clean_name}" if fallback_owner else clean_name)
        return PublishedRepo(
            url=url,
            name=target,
            visibility=visibility,
            host=self.kind,
            account=checked_account,
        )


ADAPTER = ForgejoHost()
