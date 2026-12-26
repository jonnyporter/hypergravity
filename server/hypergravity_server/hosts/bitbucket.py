"""Bitbucket Cloud REST API v2 adapter using scoped Keychain tokens."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import httpx

from .. import git_work, host_keys, words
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
    check_label,
    check_non_empty,
    check_number,
    check_ref,
    check_thread_id,
    clean_host_text,
    clean_url,
    refuse_host_secrets,
    repo_slug,
)

logger = logging.getLogger(__name__)

_API_BASE = "https://api.bitbucket.org/2.0"
_MAX_SUB_PAGES = 5
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{12,40}$")
_QUERY_ID_RE = re.compile(r"^[A-Za-z0-9{}:_.-]{1,128}$")

_PR_STATES: dict[str, RequestState] = {
    "OPEN": "open",
    "MERGED": "merged",
    "DECLINED": "closed",
    "SUPERSEDED": "closed",
}
_OPEN_ISSUE_STATES = ("new", "open", "on hold")
_CLOSED_ISSUE_STATES = ("resolved", "duplicate", "invalid", "wontfix", "closed")
_ISSUE_KINDS = frozenset({"bug", "enhancement", "proposal", "task"})
_ISSUE_PRIORITIES = frozenset({"trivial", "minor", "major", "critical", "blocker"})

_ISSUES_DISABLED = "Issues aren’t enabled on this Bitbucket repository."  # words: draft
_CLOUD_URL_INVALID = "Enter a Bitbucket Cloud address (bitbucket.org or api.bitbucket.org/2.0)."  # words: draft
_BAD_REPO = "Enter a Bitbucket workspace and repository name (workspace/repo)."  # words: draft
_TOKEN_MISSING = "Save a Bitbucket access token in Settings, Trackers before continuing."  # words: draft
_AUTH_FAILED = "Bitbucket rejected the saved token. Check its scopes or save a new key."  # words: draft
_REDIRECTED = "Bitbucket redirected the request. Nothing was sent."  # words: draft
_REOPEN_UNSUPPORTED = "Reopening a declined pull request isn’t available through the Bitbucket API. Open a new one on Bitbucket."  # words: draft
_AUTO_MERGE_UNSUPPORTED = "Bitbucket auto-merge isn’t available through the Bitbucket API. Manage it on Bitbucket."  # words: draft
_REVIEWERS_UNSUPPORTED = "Updating reviewers isn’t available with a scoped Bitbucket token. Update them on Bitbucket."  # words: draft
_LABELS_UNSUPPORTED = "Bitbucket issues only support one kind and one priority label."  # words: draft
_PUBLISH_UNSUPPORTED = "Publishing a repository isn’t available through the Bitbucket adapter. Create it on Bitbucket."  # words: draft
_BAD_PR_URL = "Enter a valid https:// pull request URL before linking."  # words: draft


def _strip_invisible(text: str) -> str:
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def _clean_text(text: str | None, *, limit: int = 0, single_line: bool = False) -> str:
    if not text:
        return ""
    cleaned = clean_host_text(_strip_invisible(text), single_line=single_line)
    cleaned = _strip_invisible(cleaned)
    if limit > 0 and len(cleaned) > limit:
        return cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def _scrub_token(text: str, token: str) -> str:
    if not text or not token:
        return text
    cleaned = text.replace(token, "(hidden: token)")
    encoded = quote(token, safe="")
    if encoded != token:
        cleaned = cleaned.replace(encoded, "(hidden: token)")
    return cleaned


def _user(raw: Any) -> str:
    if isinstance(raw, dict):
        return _clean_text(
            str(raw.get("display_name") or raw.get("nickname") or raw.get("username") or ""),
            single_line=True,
        )
    return _clean_text(str(raw or ""), single_line=True)


def _content_text(raw: Any) -> str:
    if isinstance(raw, dict):
        return str(raw.get("raw") or raw.get("html") or "")
    return str(raw or "")


def _html_link(raw: Any) -> str:
    if not isinstance(raw, dict):
        return ""
    links = raw.get("links")
    if not isinstance(links, dict):
        return ""
    html_link = links.get("html")
    return clean_url(html_link.get("href")) if isinstance(html_link, dict) else ""


def _parse_repo_parts(value: str) -> tuple[str, str]:
    parts = value.strip().strip("/").split("/")
    if len(parts) != 2:
        raise HostProblem(_BAD_REPO)
    workspace, slug = parts
    if (
        workspace in (".", "..")
        or slug in (".", "..")
        or not _SLUG_RE.fullmatch(workspace)
        or not _SLUG_RE.fullmatch(slug)
    ):
        raise HostProblem(_BAD_REPO)
    return workspace, slug


def _api_base(url: str | None) -> str:
    if not url:
        return _API_BASE
    try:
        host_keys.origin(url)
    except ValueError as exc:
        raise HostProblem(_CLOUD_URL_INVALID) from exc
    parts = urlsplit(url)
    hostname = (parts.hostname or "").lower()
    path = parts.path.rstrip("/")
    if parts.port not in (None, 443):
        raise HostProblem(_CLOUD_URL_INVALID)
    if hostname == "bitbucket.org" and path == "":
        return _API_BASE
    if hostname == "api.bitbucket.org" and path in ("", "/2.0"):
        return _API_BASE
    raise HostProblem(_CLOUD_URL_INVALID)


def _quote_bb(value: str) -> str:
    if any(ch in value for ch in ("\0", "\r", "\n")):
        raise HostProblem(words.host_missing_field("a valid search value"))
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _sha_matches(head_sha: str | None, tip: str | None) -> bool:
    if tip is None:
        return True
    if not head_sha:
        return False
    if head_sha == tip:
        return True
    # Bitbucket Cloud pull request payloads often return 12-character commit hashes.
    return (
        len(head_sha) < 40
        and len(tip) == 40
        and _HEX_SHA_RE.fullmatch(head_sha) is not None
        and _HEX_SHA_RE.fullmatch(tip) is not None
        and tip.lower().startswith(head_sha.lower())
    )


def _read_statuses(entries: list[Any]) -> list[CheckItem]:
    latest: dict[str, tuple[str, CheckItem]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_key = str(entry.get("key") or entry.get("name") or "")
        name = _clean_text(str(entry.get("name") or raw_key), single_line=True)
        if not name:
            continue
        status = str(entry.get("state") or "").upper()
        state: Literal["passed", "failed", "pending"]
        if status == "SUCCESSFUL":
            state = "passed"
        elif status in ("FAILED", "STOPPED"):
            state = "failed"
        else:
            state = "pending"
        at = str(entry.get("updated_on") or entry.get("created_on") or "")
        dedupe_key = raw_key or name
        item = CheckItem(
            name=name,
            state=state,
            conclusion=status.lower(),
            url=clean_url(entry.get("url")) or None,
            at=at or None,
            details=_clean_text(str(entry.get("description") or "")),
            run_id=_clean_text(raw_key, single_line=True) or None,
        )
        if dedupe_key not in latest or at >= latest[dedupe_key][0]:
            latest[dedupe_key] = (at, item)
    return [pair[1] for pair in latest.values()]


def _parse_id(raw: Any, *, what: str = "pull request") -> int:
    if isinstance(raw, bool):
        raise HostProblem(words.host_missing_field(f"a valid {what} number"))
    if isinstance(raw, int):
        return check_number(raw, what=what)
    if isinstance(raw, str) and raw.isascii() and raw.isdigit():
        return check_number(int(raw), what=what)
    raise HostProblem(words.host_missing_field(f"a valid {what} number"))


def _comment_sort_key(note: dict[str, Any]) -> tuple[str, int]:
    raw_id = str(note.get("id") or "")
    num_id = int(raw_id) if raw_id.isascii() and raw_id.isdigit() else 0
    return (str(note.get("created_on") or ""), num_id)


def _read_comments(entries: list[Any]) -> list[ReviewThread]:
    meta_by_id: dict[str, dict[str, Any]] = {}
    parent_by_id: dict[str, str] = {}
    by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_id = entry.get("id")
        if raw_id is None or isinstance(raw_id, bool):
            continue
        cid = str(raw_id)
        if cid not in meta_by_id:
            meta_by_id[cid] = entry
        parent = entry.get("parent")
        parent_id = parent.get("id") if isinstance(parent, dict) else None
        if parent_id is not None and not isinstance(parent_id, bool) and cid not in parent_by_id:
            parent_by_id[cid] = str(parent_id)
        if entry.get("deleted") is True:
            continue
        if cid not in by_id:
            by_id[cid] = entry
            ordered_ids.append(cid)

    def root_of(cid: str) -> str:
        current = cid
        seen: set[str] = set()
        while current not in seen:
            seen.add(current)
            pid = parent_by_id.get(current)
            if pid is None:
                return current
            if pid not in parent_by_id and pid not in meta_by_id:
                return pid
            current = pid
        return current

    grouped: dict[str, list[dict[str, Any]]] = {}
    for cid in ordered_ids:
        grouped.setdefault(root_of(cid), []).append(by_id[cid])

    threads: list[ReviewThread] = []
    for thread_id, notes in grouped.items():
        notes.sort(key=_comment_sort_key)
        first = notes[0]
        # Deleted root comments still hold inline location and resolution state.
        root = meta_by_id.get(thread_id) or by_id.get(thread_id, first)
        inline = root.get("inline") if isinstance(root.get("inline"), dict) else {}
        raw_line = inline.get("to") if inline.get("to") is not None else inline.get("from")
        body = "\n\n".join(
            cleaned
            for note in notes
            if (cleaned := _clean_text(_content_text(note.get("content"))))
        )
        threads.append(
            ReviewThread(
                id=thread_id,
                path=_clean_text(str(inline["path"]), single_line=True) if inline.get("path") else None,
                line=raw_line if isinstance(raw_line, int) and not isinstance(raw_line, bool) else None,
                author=_user(first.get("user")),
                body=body,
                resolved=bool(root.get("resolution")),
                at=first.get("created_on") or first.get("updated_on") or None,
                comment_id=str(first["id"]),
                outdated=bool(inline.get("outdated")) if inline else False,
            )
        )
    return threads


def read_pull_request(
    answer: dict[str, Any],
    tip: str | None = None,
    *,
    checks: list[CheckItem] | None = None,
    threads: list[ReviewThread] | None = None,
) -> PullRequestDetail | None:
    """Parses a Bitbucket Cloud REST v2 pull request payload."""
    raw_state = str(answer.get("state") or "OPEN").upper()
    state = _PR_STATES.get(raw_state, "open")
    source = answer.get("source") if isinstance(answer.get("source"), dict) else {}
    dest = answer.get("destination") if isinstance(answer.get("destination"), dict) else {}
    src_branch = source.get("branch") if isinstance(source.get("branch"), dict) else {}
    dst_branch = dest.get("branch") if isinstance(dest.get("branch"), dict) else {}
    src_commit = source.get("commit") if isinstance(source.get("commit"), dict) else {}
    head_sha = str(src_commit["hash"]) if src_commit.get("hash") else None
    if state != "open" and not _sha_matches(head_sha, tip):
        return None
    if checks is None:
        raw_statuses = answer.get("statuses")
        check_list = _read_statuses(raw_statuses) if isinstance(raw_statuses, list) else []
    else:
        check_list = checks
    failed = sum(item.state == "failed" for item in check_list)
    pending = any(item.state == "pending" for item in check_list)
    is_draft = bool(answer.get("draft"))
    mergeable_flag = answer.get("mergeable")
    mergeable: Literal["mergeable", "conflicting", "unknown"]
    if mergeable_flag is True:
        mergeable = "mergeable"
    elif mergeable_flag is False:
        mergeable = "conflicting"
    else:
        mergeable = "unknown"
    participants = [p for p in answer.get("participants") or [] if isinstance(p, dict)]
    changes_requested = any(str(p.get("state") or "").lower() == "changes_requested" for p in participants)
    approved = any(bool(p.get("approved")) or str(p.get("state") or "").lower() == "approved" for p in participants)
    reviewers = [who for who in (_user(r) for r in answer.get("reviewers") or []) if who]
    waits_for: WaitsFor | None = None
    if state == "open":
        if changes_requested:
            waits_for = "changes"
        elif mergeable == "conflicting":
            waits_for = "clash"
        elif pending:
            waits_for = "checks"
        elif is_draft:
            waits_for = "draft"
        elif reviewers and not approved:
            waits_for = "review"
    thread_list = threads or []
    unresolved = sum(not thread.resolved for thread in thread_list)
    raw_body = answer.get("description")
    if raw_body is None and isinstance(answer.get("summary"), dict):
        raw_body = _content_text(answer["summary"])
    return PullRequestDetail(
        number=_parse_id(answer.get("id")),
        url=_html_link(answer),
        title=_clean_text(str(answer.get("title") or ""), single_line=True),
        body=_clean_text(str(raw_body or "")),
        state=state,
        is_draft=is_draft,
        head=_clean_text(str(src_branch.get("name") or ""), single_line=True),
        base=_clean_text(str(dst_branch.get("name") or ""), single_line=True),
        head_sha=head_sha,
        author=_user(answer.get("author")),
        failed=failed if state == "open" else 0,
        waits_for=waits_for,
        unresolved_comments=unresolved,
        checks=check_list if state == "open" else [],
        threads=thread_list,
        reviewers=reviewers,
        auto_merge=False,
        mergeable=mergeable,
        updated_at=answer.get("updated_on") or answer.get("created_on") or None,
    )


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


def _read_issue(answer: dict[str, Any]) -> Issue:
    raw_state = str(answer.get("state") or "open").lower()
    raw_labels: list[Any] = [answer.get("kind"), answer.get("priority")]
    component = answer.get("component")
    if isinstance(component, dict):
        raw_labels.append(component.get("name"))
    labels = list(dict.fromkeys(_clean_text(str(lbl), single_line=True) for lbl in raw_labels if lbl))
    return Issue(
        number=_parse_id(answer.get("id"), what="issue"),
        tracker="bitbucket",
        title=_clean_text(str(answer.get("title") or ""), single_line=True),
        state="closed" if raw_state in _CLOSED_ISSUE_STATES else "open",
        labels=[lbl for lbl in labels if lbl],
        url=_html_link(answer),
        body_excerpt=_clean_text(_content_text(answer.get("content")), limit=BODY_EXCERPT_CHARS),
        author=_user(answer.get("reporter") or answer.get("author")),
        updated_at=answer.get("updated_on") or answer.get("created_on") or None,
    )


def _error_detail(response: httpx.Response, token: str) -> str:
    raw = ""
    try:
        parsed = response.json()
    except ValueError:
        raw = response.text
    else:
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                raw = str(err.get("message") or err.get("detail") or "")
            elif isinstance(err, str):
                raw = err
            elif isinstance(parsed.get("message"), str):
                raw = parsed["message"]
        if not raw:
            raw = response.text
    return _clean_text(_scrub_token(raw, token), limit=300, single_line=True)


def _issue_label_fields(labels: list[str] | None) -> dict[str, str]:
    fields: dict[str, str] = {}
    for raw in labels or ():
        clean = check_label(raw).lower()
        if clean in _ISSUE_KINDS:
            if "kind" in fields:
                raise HostNotSupported(_LABELS_UNSUPPORTED)
            fields["kind"] = clean
        elif clean in _ISSUE_PRIORITIES:
            if "priority" in fields:
                raise HostNotSupported(_LABELS_UNSUPPORTED)
            fields["priority"] = clean
        else:
            raise HostNotSupported(_LABELS_UNSUPPORTED)
    return fields


async def _send(
    method: str,
    url: str,
    *,
    token: str,
    params: dict[str, Any] | list[tuple[str, str]] | None = None,
    payload: dict[str, Any] | None = None,
    limit: float = 20.0,
) -> httpx.Response:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    async with httpx.AsyncClient(timeout=limit, follow_redirects=False, trust_env=False) as client:
        return await client.request(method, url, headers=headers, params=params, json=payload)


class BitbucketHost(Host):
    priority = 60
    kind = "bitbucket"
    cli = ""
    name = "Bitbucket"
    login_command = ""

    supports_issues = True
    supports_pull_requests = True
    auth_kind = "token"

    def __init__(self, *, url: str | None = None, project: str | None = None) -> None:
        self._url = url
        self._project = project

    def matches_remote(self, url: str) -> bool:
        plain_remote = git_work._plain_remote(url)
        if not plain_remote:
            return False
        return plain_remote.split("/", 1)[0].lower() == "bitbucket.org"

    def for_project(self, url: str | None, project: str | None) -> BitbucketHost:
        if not url and not project:
            return self
        _api_base(url)
        bound_project: str | None = None
        if project:
            workspace, slug = _parse_repo_parts(project)
            bound_project = f"{workspace}/{slug}"
        return BitbucketHost(url=url or None, project=bound_project)

    def _base(self) -> str:
        return _api_base(self._url)

    def _require_token(self, account: str | None) -> str:
        try:
            token = host_keys.keys.token(self.kind, self._url, account)
        except ValueError as exc:
            raise HostProblem(_CLOUD_URL_INVALID) from exc
        if not token:
            raise HostAuthError(_TOKEN_MISSING)
        return token

    def _refuse_secrets(self, text: str, *, what: str, where: str, token: str) -> None:
        refuse_host_secrets(text, what=what, where=where)
        if token and (token in text or quote(token, safe="") in text):
            raise HostProblem(words.host_secret_in_text(what, where))

    async def _repo_path(self, folder: str) -> str:
        raw = self._project if self._project is not None else await repo_slug(folder)
        if not raw:
            raise HostProblem(words.HOST_NO_REMOTE)
        workspace, slug = _parse_repo_parts(raw)
        return f"{self._base()}/repositories/{quote(workspace, safe='')}/{quote(slug, safe='')}"

    async def _request(
        self,
        method: str,
        url: str,
        *,
        token: str,
        action: str,
        params: dict[str, Any] | list[tuple[str, str]] | None = None,
        payload: dict[str, Any] | None = None,
        limit: float = 20.0,
    ) -> tuple[int, Any, str]:
        try:
            response = await _send(method, url, token=token, params=params, payload=payload, limit=limit)
        except httpx.TimeoutException:
            raise HostProblem(words.host_action_failed(self.name, action, "the request timed out")) from None
        except httpx.HTTPError:
            raise HostProblem(words.host_action_failed(self.name, action, "couldn’t reach Bitbucket")) from None
        status = response.status_code
        if 200 <= status < 300:
            if status == 204 or not response.content:
                return status, None, ""
            try:
                return status, response.json(), ""
            except ValueError as exc:
                raise HostProblem(words.host_invalid_reply("Bitbucket API")) from exc
        if 300 <= status < 400:
            raise HostProblem(_REDIRECTED)
        if status in (401, 403):
            raise HostAuthError(_AUTH_FAILED)
        return status, None, _error_detail(response, token)

    async def _json(
        self,
        method: str,
        url: str,
        *,
        token: str,
        action: str,
        params: dict[str, Any] | list[tuple[str, str]] | None = None,
        payload: dict[str, Any] | None = None,
        allow_not_found: bool = False,
        conflict_message: str | None = None,
        limit: float = 20.0,
    ) -> Any:
        status, data, detail = await self._request(
            method, url, token=token, action=action, params=params, payload=payload, limit=limit
        )
        if 200 <= status < 300:
            return data
        if status == 404:
            if allow_not_found:
                return None
            raise HostNotFound(words.host_action_failed(self.name, action, detail))
        if status == 409:
            raise HostConflict(conflict_message or words.host_action_failed(self.name, action, detail))
        raise HostProblem(words.host_action_failed(self.name, action, detail))

    async def _issue_json(
        self,
        method: str,
        url: str,
        *,
        repo_url: str,
        token: str,
        action: str,
        check_repo_flag: bool = False,
        params: dict[str, Any] | list[tuple[str, str]] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        status, data, detail = await self._request(
            method, url, token=token, action=action, params=params, payload=payload
        )
        if 200 <= status < 300:
            return data
        if status == 404:
            low = detail.lower()
            if "issue tracker" in low or "has_issues" in low:
                raise HostNotSupported(_ISSUES_DISABLED)
            if check_repo_flag:
                repo_status, repo_data, _ = await self._request(
                    "GET", repo_url, token=token, action="check repository issues"
                )
                if 200 <= repo_status < 300 and isinstance(repo_data, dict) and repo_data.get("has_issues") is False:
                    raise HostNotSupported(_ISSUES_DISABLED)
            raise HostNotFound(words.host_action_failed(self.name, action, detail))
        if status == 409:
            raise HostConflict(words.host_action_failed(self.name, action, detail))
        raise HostProblem(words.host_action_failed(self.name, action, detail))

    async def _fetch_pages(
        self,
        url: str,
        *,
        token: str,
        action: str,
        pagelen: int = 100,
        strict: bool = False,
    ) -> list[Any]:
        items: list[Any] = []
        for page in range(1, _MAX_SUB_PAGES + 1):
            try:
                data = await self._json(
                    "GET",
                    url,
                    token=token,
                    action=action,
                    params={"pagelen": pagelen, "page": page},
                )
            except HostAuthError:
                raise
            except HostProblem as exc:
                if strict:
                    raise
                logger.info("Bitbucket %s not read: %s", action, words.clean_error(str(exc), 200))
                break
            if not isinstance(data, dict):
                break
            values = data.get("values")
            if isinstance(values, list):
                items.extend(values)
            # Increment page locally so a server-supplied `next` URL can never redirect the token.
            if not data.get("next"):
                break
        return items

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
        if head_sha is not None and not _sha_matches(current.head_sha, head_sha):
            raise HostConflict(words.host_head_moved(number))
        return current

    async def _current_user_filter(self, field_prefix: str, token: str) -> str:
        data = await self._json("GET", f"{self._base()}/user", token=token, action="read your Bitbucket account")
        if not isinstance(data, dict):
            raise HostAuthError(_AUTH_FAILED)
        for attr in ("uuid", "account_id", "username"):
            raw = data.get(attr)
            if isinstance(raw, str) and raw.strip() and _QUERY_ID_RE.fullmatch(raw.strip()):
                return f"{field_prefix}.{attr}={_quote_bb(raw.strip())}"
        raise HostAuthError(_AUTH_FAILED)

    async def status(self, folder: str, *, account: str | None = None) -> HostStatus:
        try:
            token = self._require_token(account)
        except (HostAuthError, HostProblem):
            return HostStatus(kind=self.kind, cli=None, installed=True, signed_in=False)
        accounts = [account] if account else []
        try:
            repo_url = await self._repo_path(folder)
        except HostProblem:
            repo_url = None
        try:
            if repo_url is not None:
                try:
                    await self._json("GET", repo_url, token=token, action="check Bitbucket repository")
                except HostNotFound:
                    data = await self._json("GET", f"{self._base()}/user", token=token, action="check Bitbucket sign-in")
                else:
                    return HostStatus(kind=self.kind, cli=None, installed=True, signed_in=True, account=account, accounts=accounts)
            else:
                data = await self._json("GET", f"{self._base()}/user", token=token, action="check Bitbucket sign-in")
        except (HostAuthError, HostNotFound, HostProblem):
            return HostStatus(kind=self.kind, cli=None, installed=True, signed_in=False, accounts=accounts)
        username = _user(data) if isinstance(data, dict) else ""
        shown = account or username or None
        return HostStatus(
            kind=self.kind, cli=None,
            installed=True,
            signed_in=True,
            account=shown,
            username=username or None,
            accounts=[shown] if shown else accounts,
        )

    async def _find_by_branch(
        self, repo_url: str, branch: str, token: str, *, tip: str | None = None
    ) -> dict[str, Any] | None:
        query = f"source.branch.name={_quote_bb(branch)}"
        # Prefer open pull requests over older closed or merged ones on the same branch.
        for states in (("OPEN",), ("MERGED", "DECLINED", "SUPERSEDED")):
            for page in range(1, _MAX_SUB_PAGES + 1):
                params: list[tuple[str, str]] = [("state", st) for st in states]
                params.extend([
                    ("q", query),
                    ("sort", "-updated_on"),
                    ("pagelen", "10"),
                    ("page", str(page)),
                ])
                data = await self._json(
                    "GET",
                    f"{repo_url}/pullrequests",
                    token=token,
                    action=f"read pull request for {branch}",
                    params=params,
                    allow_not_found=True,
                )
                if not isinstance(data, dict):
                    return None
                values = data.get("values")
                if isinstance(values, list):
                    for item in values:
                        if not isinstance(item, dict):
                            continue
                        source = item.get("source") if isinstance(item.get("source"), dict) else {}
                        src_commit = source.get("commit") if isinstance(source.get("commit"), dict) else {}
                        head_sha = str(src_commit["hash"]) if src_commit.get("hash") else None
                        raw_state = str(item.get("state") or "OPEN").upper()
                        if raw_state == "OPEN" or _sha_matches(head_sha, tip):
                            return item
                if not data.get("next"):
                    break
        return None

    async def branch_request(
        self, folder: str, branch: str, account: str | None,
    ) -> git_work.PullRequest | None:
        token = self._require_token(account)
        raw = await self._find_by_branch(await self._repo_path(folder), branch, token)
        return self._summary(raw) if raw else None

    def _summary(self, raw: Any) -> git_work.PullRequest:
        if not isinstance(raw, dict) or not (url := _html_link(raw)):
            raise HostProblem(words.host_invalid_reply(self.name))
        return git_work.PullRequest(url=url, number=_parse_id(raw.get("id")), state="OPEN",
                                    title=_clean_text(str(raw.get("title") or ""), single_line=True))

    def check_request(self, title: str, body: str, account: str | None) -> None:
        token = self._require_token(account)
        for field, value in (("title", title), ("body", body)):
            self._refuse_secrets(value, what="pull request", where=field, token=token)

    async def create_request(
        self, folder: str, branch: str, base: str | None, title: str, body: str, draft: bool,
        account: str | None,
    ) -> git_work.PullRequest:
        self.check_request(title, body, account)
        payload: dict[str, Any] = {"title": title, "description": body, "draft": draft,
                                   "source": {"branch": {"name": branch}}}
        if base:
            payload["destination"] = {"branch": {"name": base}}
        raw = await self._json("POST", f"{await self._repo_path(folder)}/pullrequests",
                               token=self._require_token(account), payload=payload, action="open pull request")
        return self._summary(raw)

    async def view_request(
        self,
        folder: str,
        ref: str | int,
        *,
        tip: str | None = None,
        account: str | None = None,
        include_threads: bool = False,
    ) -> PullRequestDetail | None:
        token = self._require_token(account)
        repo_url = await self._repo_path(folder)
        if isinstance(ref, bool):
            raise HostProblem(words.host_missing_field("a valid pull request number"))
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isascii() and ref.isdigit()):
            number = _parse_id(ref)
            parsed = await self._json(
                "GET",
                f"{repo_url}/pullrequests/{number}",
                token=token,
                action=f"read pull request {number}",
                allow_not_found=True,
            )
            if parsed is None:
                return None
            if not isinstance(parsed, dict):
                raise HostProblem(words.host_invalid_reply("Bitbucket API"))
        else:
            branch = check_ref(str(ref))
            parsed = await self._find_by_branch(repo_url, branch, token, tip=tip)
            if parsed is None:
                return None
        try:
            detail = read_pull_request(parsed, tip)
        except (KeyError, TypeError, ValueError, AttributeError, HostProblem) as exc:
            raise HostProblem(words.host_invalid_reply("Bitbucket API")) from exc
        if detail is None or detail.state != "open":
            return detail
        raw_statuses = await self._fetch_pages(
            f"{repo_url}/pullrequests/{detail.number}/statuses",
            token=token,
            action=f"read build statuses for pull request {detail.number}",
            strict=True,
        )
        checks = _read_statuses(raw_statuses)
        threads: list[ReviewThread] | None = None
        if include_threads:
            raw_comments = await self._fetch_pages(
                f"{repo_url}/pullrequests/{detail.number}/comments",
                token=token,
                action=f"read comments for pull request {detail.number}",
            )
            threads = _read_comments(raw_comments)
        return read_pull_request(parsed, tip, checks=checks, threads=threads)

    async def check_logs(
        self, folder: str, detail: PullRequestDetail, *, account: str | None = None
    ) -> str:
        self._require_token(account)
        failed = [check for check in detail.checks if check.state == "failed"]
        if not failed:
            return ""
        lines = [
            f"- {check.name} ({check.conclusion or 'failed'})" + (f": {check.details}" if check.details else "")
            for check in failed
        ]
        return _clean_text("\n".join(lines), limit=MAX_LOG_CHARS)

    async def list_requests(
        self,
        folder: str,
        *,
        view: RequestView = "open",
        page: int = 1,
        page_size: int = PAGE_SIZE,
        account: str | None = None,
    ) -> PullRequestPage:
        token = self._require_token(account)
        repo_url = await self._repo_path(folder)
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        params: dict[str, Any] = {"state": "OPEN", "pagelen": safe_size, "page": safe_page}
        if view == "mine":
            params["q"] = await self._current_user_filter("author", token)
        elif view == "review":
            params["q"] = await self._current_user_filter("reviewers", token)
        data = await self._json(
            "GET",
            f"{repo_url}/pullrequests",
            token=token,
            action="list pull requests",
            params=params,
            limit=25,
        )
        if not isinstance(data, dict) or not isinstance(data.get("values"), list):
            raise HostProblem(words.host_invalid_reply("Bitbucket API"))
        items: list[PullRequestSummary] = []
        for entry in data["values"]:
            if not isinstance(entry, dict):
                continue
            try:
                detail = read_pull_request(entry, tip=None)
            except (KeyError, TypeError, ValueError, AttributeError, HostProblem):
                continue
            if detail is not None:
                items.append(_to_summary(detail))
        return PullRequestPage(requests=items, page=safe_page, has_more=bool(data.get("next")))

    async def merge_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        squash: bool = False,
        account: str | None = None,
    ) -> None:
        token = self._require_token(account)
        repo_url = await self._repo_path(folder)
        await self.require_head(folder, number, head_sha, account=account)
        await self._json(
            "POST",
            f"{repo_url}/pullrequests/{number}/merge",
            token=token,
            action=f"merge pull request {number}",
            payload={"merge_strategy": "squash" if squash else "merge_commit"},
            conflict_message=words.host_head_moved(number),
            limit=30,
        )

    async def set_ready(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        token = self._require_token(account)
        repo_url = await self._repo_path(folder)
        current = await self.require_head(folder, number, head_sha, account=account)
        if not current.is_draft:
            return
        try:
            data = await self._json(
                "PUT",
                f"{repo_url}/pullrequests/{number}",
                token=token,
                action=f"mark pull request {number} ready",
                payload={"draft": False},
            )
        except (HostAuthError, HostConflict, HostNotFound):
            raise
        except HostProblem as exc:
            raise HostNotSupported(words.host_ready_unsupported(self.name, "Bitbucket API")) from exc
        if not isinstance(data, dict) or data.get("draft") is True:
            raise HostNotSupported(words.host_ready_unsupported(self.name, "Bitbucket API"))

    async def close_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        token = self._require_token(account)
        repo_url = await self._repo_path(folder)
        await self.require_head(folder, number, head_sha, account=account)
        await self._json(
            "POST",
            f"{repo_url}/pullrequests/{number}/decline",
            token=token,
            action=f"decline pull request {number}",
            conflict_message=words.host_head_moved(number),
        )

    async def reopen_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        check_number(number)
        self._require_token(account)
        raise HostNotSupported(_REOPEN_UNSUPPORTED)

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
        raise HostNotSupported(_AUTO_MERGE_UNSUPPORTED)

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
        token = self._require_token(account)
        clean_thread = check_thread_id(thread_id)
        if not clean_thread.isdigit() or int(clean_thread) < 1:
            raise HostProblem(words.host_missing_field("a valid comment thread"))
        clean_body = check_non_empty(body, what="a reply")
        self._refuse_secrets(clean_body, what="pull request", where="reply", token=token)
        repo_url = await self._repo_path(folder)
        await self.require_head(folder, number, head_sha, account=account)
        await self._json(
            "POST",
            f"{repo_url}/pullrequests/{number}/comments",
            token=token,
            action=f"reply on pull request {number}",
            payload={"content": {"raw": clean_body}, "parent": {"id": int(clean_thread)}},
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
        check_number(number)
        self._require_token(account)
        if not any(r.strip() for r in reviewers):
            raise HostProblem(words.host_missing_field("at least 1 reviewer"))
        raise HostNotSupported(_REVIEWERS_UNSUPPORTED)

    async def update_base(
        self,
        folder: str,
        number: int,
        base: str,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        token = self._require_token(account)
        clean_base = check_ref(base, what="target branch")
        repo_url = await self._repo_path(folder)
        await self.require_head(folder, number, head_sha, account=account)
        await self._json(
            "PUT",
            f"{repo_url}/pullrequests/{number}",
            token=token,
            action=f"retarget pull request {number}",
            payload={"destination": {"branch": {"name": clean_base}}},
        )

    async def link_pr(self, folder: str, number: int, url: str, *, account: str | None = None) -> None:
        token = self._require_token(account)
        check_number(number, what="issue")
        cleaned = clean_url(url)
        if not cleaned or not cleaned.startswith("https://"):
            raise HostProblem(_BAD_PR_URL)
        self._refuse_secrets(cleaned, what="issue", where="link", token=token)
        repo_url = await self._repo_path(folder)
        await self._issue_json(
            "POST",
            f"{repo_url}/issues/{number}/comments",
            repo_url=repo_url,
            token=token,
            action="link the pull request",
            check_repo_flag=True,
            payload={"content": {"raw": cleaned}},
        )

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
        token = self._require_token(account)
        repo_url = await self._repo_path(folder)
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        clauses: list[str] = []
        if state == "open":
            clauses.append("(" + " OR ".join(f"state = {_quote_bb(s)}" for s in _OPEN_ISSUE_STATES) + ")")
        elif state == "closed":
            clauses.append("(" + " OR ".join(f"state = {_quote_bb(s)}" for s in _CLOSED_ISSUE_STATES) + ")")
        if needle := query.strip():
            self._refuse_secrets(needle, what="issue", where="search", token=token)
            quoted = _quote_bb(needle)
            clauses.append(f"(title ~ {quoted} OR content.raw ~ {quoted})")
        params: dict[str, Any] = {"pagelen": safe_size, "page": safe_page}
        if clauses:
            params["q"] = " AND ".join(clauses)
        data = await self._issue_json(
            "GET",
            f"{repo_url}/issues",
            repo_url=repo_url,
            token=token,
            action="list issues",
            check_repo_flag=True,
            params=params,
        )
        if not isinstance(data, dict) or not isinstance(data.get("values"), list):
            raise HostProblem(words.host_invalid_reply("Bitbucket API"))
        items: list[Issue] = []
        for entry in data["values"]:
            if not isinstance(entry, dict):
                continue
            try:
                items.append(_read_issue(entry))
            except (KeyError, TypeError, ValueError, AttributeError, HostProblem):
                continue
        return IssuePage(
            tracker=self.kind,
            issues=items,
            page=safe_page,
            has_more=bool(data.get("next")),
        )

    async def create_issue(
        self,
        folder: str,
        title: str,
        body: str = "",
        *,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue:
        token = self._require_token(account)
        clean_title = check_non_empty(title, what="an issue title")
        self._refuse_secrets(clean_title, what="issue", where="title", token=token)
        self._refuse_secrets(body, what="issue", where="body", token=token)
        for lbl in labels or ():
            self._refuse_secrets(check_label(lbl), what="issue", where="labels", token=token)
        label_fields = _issue_label_fields(labels)
        payload: dict[str, Any] = {"title": clean_title, **label_fields}
        if body:
            payload["content"] = {"raw": body}
        repo_url = await self._repo_path(folder)
        data = await self._issue_json(
            "POST",
            f"{repo_url}/issues",
            repo_url=repo_url,
            token=token,
            action="create the issue",
            check_repo_flag=True,
            payload=payload,
        )
        if not isinstance(data, dict):
            raise HostProblem(words.host_invalid_reply("Bitbucket API"))
        try:
            return _read_issue(data)
        except (KeyError, TypeError, ValueError, AttributeError, HostProblem) as exc:
            raise HostProblem(words.host_invalid_reply("Bitbucket API")) from exc

    async def update_issue(
        self,
        folder: str,
        number: int,
        *,
        state: Literal["open", "closed"] | None = None,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue:
        token = self._require_token(account)
        check_number(number, what="issue")
        if state is None and labels is None:
            raise HostProblem(words.host_missing_field("a state or label update"))
        payload: dict[str, Any] = {}
        if state is not None:
            payload["state"] = "closed" if state == "closed" else "open"
        if labels is not None:
            for lbl in labels:
                self._refuse_secrets(check_label(lbl), what="issue", where="labels", token=token)
            payload.update(_issue_label_fields(labels))
        if not payload:
            raise HostProblem(words.host_missing_field("a state or label update"))
        repo_url = await self._repo_path(folder)
        data = await self._issue_json(
            "PUT",
            f"{repo_url}/issues/{number}",
            repo_url=repo_url,
            token=token,
            action=f"update issue {number}",
            check_repo_flag=True,
            payload=payload,
        )
        if not isinstance(data, dict):
            raise HostProblem(words.host_invalid_reply("Bitbucket API"))
        try:
            return _read_issue(data)
        except (KeyError, TypeError, ValueError, AttributeError, HostProblem) as exc:
            raise HostProblem(words.host_invalid_reply("Bitbucket API")) from exc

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
        raise HostNotSupported(_PUBLISH_UNSUPPORTED)


ADAPTER = BitbucketHost()
