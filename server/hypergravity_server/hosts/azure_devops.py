"""Azure DevOps tracker and pull request adapter over REST v7.1."""

from __future__ import annotations

import base64
import html
import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote, unquote, urlencode, urlsplit

import httpx

from .. import git_run, git_work, host_keys, words
from ..agents.keychain import KeychainError
from ..files.hiding import Values, without_secrets
from ..files.net import get_global_values, set_global_source
from ..git_run import GitProblem
from ..hyg.words import plain
from ..mcp_client import (
    MAX_HTTP_BODY_BYTES,
    McpError,
    McpSsrfError,
    Resolver,
    _prepare_pinned_request,
    make_http_client,
    read_limited_body,
    validate_outbound_url,
)
from ..outcomes import load_project_values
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
    check_label,
    check_non_empty,
    check_number,
    check_ref,
    check_repo_name,
    check_thread_id,
    clean_host_text,
    clean_url,
    cli_installed,
    is_auth_error,
    is_not_found_error,
    refuse_host_secrets,
    slice_page,
)

logger = logging.getLogger(__name__)

AZURE_DEVOPS_ID = "azure_devops"
AZURE_DEVOPS_DEFAULT_URL = "https://dev.azure.com"
AZURE_DEVOPS_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
API_VERSION = "7.1"
COMMENTS_API_VERSION = "7.1-preview.4"
POLICY_API_VERSION = "7.1-preview.1"
CONNECTION_API_VERSION = "7.1-preview"

_ZERO_GUID = "00000000-0000-0000-0000-000000000000"
_MAX_UNESCAPE_PASSES = 16
_MAX_WIQL_ITEMS = 1000
_MAX_LOG_TASKS = 4
_REQUEST_TIMEOUT = 30.0
_DEFAULT_AUTH_HOST = "dev.azure.com"
_CLOSED_STATES = frozenset({"closed", "done", "resolved", "removed"})
_RESOLVED_THREAD_STATES = frozenset({"fixed", "wontfix", "closed", "bydesign"})
_PASSED_POLICIES = frozenset({"approved", "notapplicable"})
_FAILED_POLICIES = frozenset({"rejected", "broken"})
_PR_STATES: dict[str, RequestState] = {
    "active": "open",
    "completed": "merged",
    "abandoned": "closed",
}
_VSTS_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.visualstudio\.com$")
_SIGNIN_HOST_RE = re.compile(r"(?:^|\.)(?:vssps\.visualstudio\.com|login\.microsoftonline\.com|login\.live\.com)$")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_PR_URL_RE = re.compile(
    r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?/(?:[\w./~-]|%20)+/"
    r"(?:pull|pulls|merge_requests|pull-requests|_pullRequest|pullrequest)/[1-9][0-9]*$"
)
_BAD_ENCODED_RE = re.compile(r"%(?:2f|5c|00)", re.IGNORECASE)
_INVISIBLE_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)
_SCRIPT_OR_STYLE_RE = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_SCRIPT_OR_STYLE_RE = re.compile(r"<(script|style)\b.*", re.IGNORECASE | re.DOTALL)

_NOT_SIGNED_IN = "Not signed in to Azure DevOps. Run `az login` or save a token in Settings, Trackers."  # words: draft
_INVALID_REPLY = "Couldn’t read the reply from Azure DevOps."  # words: draft
_NO_PROJECT = "Set an Azure DevOps org/project before managing work items."  # words: draft
_NO_REPO = "No Azure DevOps repository is set for this project."  # words: draft
_BAD_TARGET = "Check the Azure DevOps address and org/project."  # words: draft
_PUBLISH_UNSUPPORTED = "Publishing a new Azure DevOps repository isn’t available yet."  # words: draft


@dataclass(frozen=True)
class _Target:
    origin_url: str
    path_prefix: str
    project: str | None
    repo: str | None = None

    @property
    def api_base(self) -> str:
        return f"{self.origin_url}{self.path_prefix}"

    @property
    def project_base(self) -> str:
        if not self.project:
            raise HostProblem(_NO_PROJECT)
        return f"{self.api_base}/{quote(self.project, safe='')}"

    @property
    def repo_base(self) -> str:
        if not self.project or not self.repo:
            raise HostProblem(_NO_REPO)
        return f"{self.project_base}/_apis/git/repositories/{quote(self.repo, safe='')}"


@dataclass(frozen=True)
class _Auth:
    header: str
    secrets: tuple[str, ...]
    account: str | None = None


def _strip_markup(text: str) -> str:
    current = text
    for _ in range(_MAX_UNESCAPE_PASSES):
        if "<" not in current and "&" not in current:
            break
        unescaped = html.unescape(current)
        if unescaped == current:
            break
        current = unescaped
    while True:
        cleaned = _SCRIPT_OR_STYLE_RE.sub("", current)
        if cleaned == current:
            break
        current = cleaned
    return _UNCLOSED_SCRIPT_OR_STYLE_RE.sub("", current)


def _scrub_explicit(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    result = text
    for secret in extra_secrets:
        if secret:
            result = result.replace(secret, "(hidden: token)")
    return result


def _clean_text(
    raw: Any,
    *,
    limit: int = 0,
    single_line: bool = False,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> str:
    if raw is None:
        return ""
    text = _scrub_explicit(_strip_markup(_INVISIBLE_RE.sub("", str(raw))), extra_secrets)
    if project_values is not None:
        text = project_values.out_of(text)
    cleaned = clean_host_text(text, limit=0, single_line=single_line)
    # Re-apply known secrets after tag removal in case markup split a secret value.
    cleaned = _scrub_explicit(cleaned, extra_secrets)
    if project_values is not None:
        cleaned = project_values.out_of(cleaned)
    if limit > 0 and len(cleaned) > limit:
        return cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def _clean_log_text(
    raw: Any,
    *,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> str:
    """Scrubs plain-text build logs without stripping angle brackets or `<script`/`<style` text."""
    if raw is None:
        return ""
    text = _scrub_explicit(str(raw), extra_secrets)
    if project_values is not None:
        text = project_values.out_of(text)
    if values := get_global_values():
        text = values.out_of(text)
    stripped = words._DCS_CODES.sub("", words._OSC_CODES.sub("", text))
    stripped = words._ESC_CODES.sub("", words._ANSI_CODES.sub("", stripped))
    normalized = stripped.replace("\r\n", "\n").replace("\r", "\n")
    safe = "".join(ch if ch.isprintable() or ch in ("\n", "\t") else " " for ch in normalized)
    cleaned = without_secrets(plain(safe, strict=False))
    cleaned = _scrub_explicit(cleaned, extra_secrets)
    if project_values is not None:
        cleaned = project_values.out_of(cleaned)
    if values := get_global_values():
        cleaned = values.out_of(cleaned)
    return cleaned.strip()


def _tail_lines(text: str, limit: int) -> str:
    """Keeps the tail of a log without splitting a leading line that could hold a partial secret."""
    if not text or limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    tail = text[-limit:]
    if "\n" in tail:
        tail = tail.split("\n", 1)[1]
    return tail.strip() or text[-limit:].strip()


def _clean_issue_url(
    raw: Any,
    *,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> str:
    cleaned = clean_url(raw)
    if not cleaned:
        return ""
    if _scrub_explicit(cleaned, extra_secrets) != cleaned:
        return ""
    if project_values is not None and project_values.out_of(cleaned) != cleaned:
        return ""
    return cleaned


def _clean_raw_error(
    raw: str,
    *,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> str:
    text = _scrub_explicit(raw, extra_secrets)
    if project_values is not None:
        text = project_values.out_of(text)
    if values := get_global_values():
        text = values.out_of(text)
    return _clean_text(without_secrets(text), single_line=True, project_values=project_values, extra_secrets=extra_secrets)


async def _load_values(folder: str) -> Values | None:
    if not folder or not os.path.isdir(folder):
        return None
    try:
        return await load_project_values(folder)
    except (OSError, TimeoutError, GitProblem):
        raise HostProblem(words.HOST_SCRUB_FAILED) from None


def _check_segment(raw: str, *, allow_encoded_space: bool = False) -> str:
    if not raw or _BAD_ENCODED_RE.search(raw):
        raise HostProblem(_BAD_TARGET)
    value = unquote(raw) if allow_encoded_space else raw
    cleaned = value.strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or ".." in cleaned
        or cleaned.startswith("-")
        or "/" in cleaned
        or "\\" in cleaned
        or "%" in cleaned
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)
        or not host_keys.safe(cleaned)
    ):
        raise HostProblem(_BAD_TARGET)
    return cleaned


def _split_url(url: str) -> tuple[str, str]:
    cleaned = url.strip().rstrip("/")
    if not cleaned or not host_keys.safe(cleaned) or "\\" in cleaned:
        raise HostProblem(_BAD_TARGET)
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise HostProblem(_BAD_TARGET)
    try:
        parsed = urlsplit(cleaned)
        origin = host_keys.origin(f"{parsed.scheme}://{parsed.netloc}")
    except ValueError:
        raise HostProblem(_BAD_TARGET) from None
    if parsed.query or parsed.fragment or parsed.username is not None or parsed.password is not None:
        raise HostProblem(_BAD_TARGET)
    raw_segments = [seg for seg in parsed.path.split("/") if seg]
    segments = [quote(_check_segment(seg, allow_encoded_space=True), safe="") for seg in raw_segments]
    # Keep default port omitted so generated web links stay readable.
    default_host = f"https://{parsed.hostname}"
    origin_url = default_host if (parsed.port in (None, 443)) else origin
    path_prefix = "/" + "/".join(segments) if segments else ""
    return origin_url, path_prefix


def _parse_ado_remote(url: str, *, allowed_host: str | None = None) -> _Target | None:
    plain = git_work._plain_remote(url)
    if not plain or "/" not in plain:
        return None
    raw_host, rest = plain.split("/", 1)
    host = raw_host.lower().rstrip(".")
    parts = [part for part in rest.strip("/").split("/") if part]
    try:
        if host == _DEFAULT_AUTH_HOST:
            if len(parts) == 4 and parts[2] == "_git":
                org = _check_segment(parts[0], allow_encoded_space=True)
                project = _check_segment(parts[1], allow_encoded_space=True)
                repo = _check_segment(parts[3], allow_encoded_space=True)
                return _Target(AZURE_DEVOPS_DEFAULT_URL, f"/{quote(org, safe='')}", project, repo)
            return None
        if host == "ssh.dev.azure.com":
            if len(parts) == 4 and parts[0] == "v3":
                org = _check_segment(parts[1], allow_encoded_space=True)
                project = _check_segment(parts[2], allow_encoded_space=True)
                repo = _check_segment(parts[3], allow_encoded_space=True)
                return _Target(AZURE_DEVOPS_DEFAULT_URL, f"/{quote(org, safe='')}", project, repo)
            return None
        if host == "vs-ssh.visualstudio.com":
            if len(parts) == 4 and parts[0] == "v3":
                org = _check_segment(parts[1], allow_encoded_space=True)
                project = _check_segment(parts[2], allow_encoded_space=True)
                repo = _check_segment(parts[3], allow_encoded_space=True)
                if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", org):
                    return None
                return _Target(f"https://{org.lower()}.visualstudio.com", "", project, repo)
            return None
        if _VSTS_HOST_RE.fullmatch(host):
            if len(parts) == 3 and parts[1] == "_git":
                project = _check_segment(parts[0], allow_encoded_space=True)
                repo = _check_segment(parts[2], allow_encoded_space=True)
                return _Target(f"https://{host}", "", project, repo)
            if len(parts) == 4 and parts[2] == "_git":
                collection = _check_segment(parts[0], allow_encoded_space=True)
                project = _check_segment(parts[1], allow_encoded_space=True)
                repo = _check_segment(parts[3], allow_encoded_space=True)
                return _Target(f"https://{host}", f"/{quote(collection, safe='')}", project, repo)
            return None
        if allowed_host and host == allowed_host.lower().rstrip(".") and len(parts) >= 4 and parts[-2] == "_git":
            prefix_segs = [quote(_check_segment(seg, allow_encoded_space=True), safe="") for seg in parts[:-3]]
            project = _check_segment(parts[-3], allow_encoded_space=True)
            repo = _check_segment(parts[-1], allow_encoded_space=True)
            prefix = "/" + "/".join(prefix_segs) if prefix_segs else ""
            return _Target(f"https://{host}", prefix, project, repo)
    except HostProblem:
        return None
    return None


def _parse_binding(url: str | None, project: str | None) -> tuple[str, str, str | None, str | None]:
    origin_url, path_prefix = _split_url(url or AZURE_DEVOPS_DEFAULT_URL)
    host = (urlsplit(origin_url).hostname or "").lower()
    if project is None or not project.strip():
        return origin_url, path_prefix, None, None
    raw_parts = project.strip().strip("/").split("/")
    if len(raw_parts) > 3:
        raise HostProblem(_BAD_TARGET)
    segs = [_check_segment(part, allow_encoded_space=True) for part in raw_parts]
    if not path_prefix:
        if len(segs) == 1:
            if host != "vs-ssh.visualstudio.com" and _VSTS_HOST_RE.fullmatch(host):
                return origin_url, "", segs[0], None
            raise HostProblem(_NO_PROJECT)
        if len(segs) == 2:
            return origin_url, f"/{quote(segs[0], safe='')}", segs[1], None
        return origin_url, f"/{quote(segs[0], safe='')}", segs[1], segs[2]
    last_seg = unquote(path_prefix.rsplit("/", 1)[-1])
    if len(segs) == 1:
        return origin_url, path_prefix, segs[0], None
    if len(segs) == 2:
        if segs[0].lower() == last_seg.lower():
            return origin_url, path_prefix, segs[1], None
        return origin_url, f"{path_prefix}/{quote(segs[0], safe='')}", segs[1], None
    if segs[0].lower() == last_seg.lower():
        return origin_url, path_prefix, segs[1], segs[2]
    return origin_url, f"{path_prefix}/{quote(segs[0], safe='')}", segs[1], segs[2]


def _check_pr_url(url: str) -> str:
    cleaned = url.strip()
    if (
        not _PR_URL_RE.fullmatch(cleaned)
        or clean_url(cleaned) != cleaned
        or ".." in cleaned.split("/")
        or ".." in unquote(cleaned).split("/")
    ):
        raise HostProblem(words.host_missing_field("an HTTPS pull request address"))  # words: draft
    refuse_host_secrets(cleaned, what="issue", where="link")
    return cleaned


def _check_reviewer(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned or not _UUID_RE.fullmatch(cleaned):
        raise HostProblem(words.host_missing_field("a valid reviewer ID"))  # words: draft
    return cleaned


def _check_wiql_text(text: str, *, what: str) -> str:
    if "\0" in text or "\r" in text or "\n" in text:
        raise HostProblem(words.host_missing_field(what))
    return text.replace("'", "''")


def _strip_ref_prefix(ref: Any) -> str:
    text = str(ref or "").strip()
    return text.removeprefix("refs/heads/")


def _author(raw: Any, *, project_values: Values | None = None, extra_secrets: tuple[str, ...] = ()) -> str:
    if isinstance(raw, Mapping):
        value = raw.get("displayName") or raw.get("uniqueName") or raw.get("name") or ""
    else:
        value = raw or ""
    return _clean_text(value, single_line=True, project_values=project_values, extra_secrets=extra_secrets)


def _split_tags(
    raw: Any,
    *,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> list[str]:
    if not raw:
        return []
    parts = raw if isinstance(raw, list) else str(raw).split(";")
    labels: list[str] = []
    for part in parts:
        cleaned = _clean_text(part, single_line=True, project_values=project_values, extra_secrets=extra_secrets)
        if cleaned:
            labels.append(cleaned)
    return labels


def _read_issue(
    entry: Mapping[str, Any],
    *,
    target: _Target,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> Issue:
    raw_id = entry.get("id")
    if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id < 1:
        raise ValueError("Invalid work item ID")
    fields = entry.get("fields") if isinstance(entry.get("fields"), Mapping) else {}
    links = entry.get("_links") if isinstance(entry.get("_links"), Mapping) else {}
    html_link = links.get("html") if isinstance(links.get("html"), Mapping) else {}
    raw_url = html_link.get("href") or f"{target.project_base}/_workitems/edit/{raw_id}"
    raw_state = str(fields.get("System.State") or "").strip().lower()
    return Issue(
        number=raw_id,
        tracker=AZURE_DEVOPS_ID,
        title=_clean_text(
            fields.get("System.Title"),
            single_line=True,
            project_values=project_values,
            extra_secrets=extra_secrets,
        ),
        state="closed" if raw_state in _CLOSED_STATES else "open",
        labels=_split_tags(fields.get("System.Tags"), project_values=project_values, extra_secrets=extra_secrets),
        url=_clean_issue_url(raw_url, project_values=project_values, extra_secrets=extra_secrets),
        body_excerpt=_clean_text(
            fields.get("System.Description"),
            limit=BODY_EXCERPT_CHARS,
            project_values=project_values,
            extra_secrets=extra_secrets,
        ),
        author=_author(fields.get("System.CreatedBy"), project_values=project_values, extra_secrets=extra_secrets),
        updated_at=(
            _clean_text(
                fields.get("System.ChangedDate"),
                single_line=True,
                project_values=project_values,
                extra_secrets=extra_secrets,
            )
            or None
        ),
    )


def _read_threads(
    payload: Mapping[str, Any],
    *,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> list[ReviewThread]:
    raw_threads = payload.get("value")
    if not isinstance(raw_threads, list):
        return []
    threads: list[ReviewThread] = []
    for entry in raw_threads:
        if not isinstance(entry, Mapping) or entry.get("isDeleted") or entry.get("id") is None:
            continue
        raw_comments = entry.get("comments") if isinstance(entry.get("comments"), list) else []
        comments = [
            c
            for c in raw_comments
            if isinstance(c, Mapping)
            and not c.get("isDeleted")
            and str(c.get("commentType") or "text").lower() != "system"
        ]
        if not comments:
            continue
        first = comments[0]
        body = "\n\n".join(
            part
            for c in comments
            if (
                part := _clean_text(
                    c.get("content"), project_values=project_values, extra_secrets=extra_secrets
                )
            )
        )
        ctx = entry.get("threadContext") if isinstance(entry.get("threadContext"), Mapping) else {}
        raw_path = str(ctx.get("filePath") or "").lstrip("/")
        right = ctx.get("rightFileStart") if isinstance(ctx.get("rightFileStart"), Mapping) else {}
        left = ctx.get("leftFileStart") if isinstance(ctx.get("leftFileStart"), Mapping) else {}
        raw_line = right.get("line") or left.get("line")
        status = str(entry.get("status") or "active").strip().lower()
        threads.append(
            ReviewThread(
                id=str(entry["id"]),
                path=(
                    _clean_text(raw_path, single_line=True, project_values=project_values, extra_secrets=extra_secrets)
                    if raw_path
                    else None
                ),
                line=int(raw_line) if isinstance(raw_line, int) and not isinstance(raw_line, bool) else None,
                author=_author(first.get("author"), project_values=project_values, extra_secrets=extra_secrets),
                body=body,
                resolved=status in _RESOLVED_THREAD_STATES,
                at=(
                    _clean_text(
                        first.get("publishedDate") or first.get("lastUpdatedDate"),
                        single_line=True,
                        project_values=project_values,
                        extra_secrets=extra_secrets,
                    )
                    or None
                ),
                comment_id=str(first["id"]) if first.get("id") is not None else None,
            )
        )
    return threads


def _read_policies(
    payload: Mapping[str, Any],
    *,
    target: _Target,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> list[CheckItem]:
    raw_items = payload.get("value")
    if not isinstance(raw_items, list):
        return []
    checks: list[CheckItem] = []
    for entry in raw_items:
        if not isinstance(entry, Mapping):
            continue
        cfg = entry.get("configuration") if isinstance(entry.get("configuration"), Mapping) else {}
        if cfg.get("isEnabled") is False or cfg.get("isDeleted") is True:
            continue
        status = str(entry.get("status") or "").strip().lower()
        state: Literal["passed", "failed", "pending"]
        if status in _PASSED_POLICIES:
            state = "passed"
        elif status in _FAILED_POLICIES:
            state = "failed"
        else:
            state = "pending"
        settings = cfg.get("settings") if isinstance(cfg.get("settings"), Mapping) else {}
        policy_type = cfg.get("type") if isinstance(cfg.get("type"), Mapping) else {}
        type_name = _clean_text(
            policy_type.get("displayName"),
            single_line=True,
            project_values=project_values,
            extra_secrets=extra_secrets,
        )
        name = (
            _clean_text(
                settings.get("displayName"),
                single_line=True,
                project_values=project_values,
                extra_secrets=extra_secrets,
            )
            or type_name
            or "policy"
        )
        workflow = type_name if type_name and type_name != name else ""
        ctx = entry.get("context") if isinstance(entry.get("context"), Mapping) else {}
        build_id = ctx.get("buildId")
        run_id = str(build_id) if isinstance(build_id, int) and not isinstance(build_id, bool) and build_id > 0 else None
        raw_url = ctx.get("url") or (f"{target.project_base}/_build/results?buildId={run_id}" if run_id else "")
        raw_detail = ctx.get("statusMessage") or ctx.get("buildDefinitionName") or (
            "blocking" if cfg.get("isBlocking") else "optional"
        )
        checks.append(
            CheckItem(
                name=name,
                workflow=workflow,
                state=state,
                conclusion=status or "pending",
                url=_clean_issue_url(raw_url, project_values=project_values, extra_secrets=extra_secrets) or None,
                at=(
                    _clean_text(
                        entry.get("completedDate") or entry.get("startedDate"),
                        single_line=True,
                        project_values=project_values,
                        extra_secrets=extra_secrets,
                    )
                    or None
                ),
                details=_clean_text(
                    raw_detail,
                    single_line=True,
                    project_values=project_values,
                    extra_secrets=extra_secrets,
                ),
                run_id=run_id,
            )
        )
    return checks


def _waits_for(
    *,
    state: RequestState,
    is_draft: bool,
    mergeable: Literal["mergeable", "conflicting", "unknown"],
    pending: bool,
    changes_requested: bool,
    reviewers_raw: list[Mapping[str, Any]],
) -> WaitsFor | None:
    if state != "open":
        return None
    if changes_requested:
        return "changes"
    if mergeable == "conflicting":
        return "clash"
    if pending:
        return "checks"
    if is_draft:
        return "draft"
    if reviewers_raw and all(int(r.get("vote") or 0) == 0 for r in reviewers_raw):
        return "review"
    return None


def _read_pr(
    entry: Mapping[str, Any],
    *,
    target: _Target,
    tip: str | None = None,
    checks: list[CheckItem] | None = None,
    threads: list[ReviewThread] | None = None,
    project_values: Values | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> PullRequestDetail | None:
    raw_id = entry.get("pullRequestId")
    if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id < 1:
        raise ValueError("Invalid pull request ID")
    raw_status = str(entry.get("status") or "active").strip().lower()
    state = _PR_STATES.get(raw_status, "open")
    last_src = entry.get("lastMergeSourceCommit") if isinstance(entry.get("lastMergeSourceCommit"), Mapping) else {}
    head_sha = str(last_src.get("commitId") or "").strip() or None
    if state != "open" and tip is not None and head_sha != tip:
        return None
    is_draft = bool(entry.get("isDraft"))
    merge_status = str(entry.get("mergeStatus") or "").strip().lower()
    mergeable: Literal["mergeable", "conflicting", "unknown"]
    if merge_status == "conflicts":
        mergeable = "conflicting"
    elif merge_status == "succeeded":
        mergeable = "mergeable"
    else:
        mergeable = "unknown"
    reviewers_raw = [r for r in entry.get("reviewers") or [] if isinstance(r, Mapping)]
    reviewers = [
        who
        for r in reviewers_raw
        if (who := _author(r, project_values=project_values, extra_secrets=extra_secrets))
    ]
    changes_requested = any(
        isinstance(r.get("vote"), int) and not isinstance(r.get("vote"), bool) and r["vote"] < 0
        for r in reviewers_raw
    )
    check_list = checks or []
    thread_list = threads or []
    failed = sum(item.state == "failed" for item in check_list)
    pending = any(item.state == "pending" for item in check_list)
    unresolved = sum(not thread.resolved for thread in thread_list)
    links = entry.get("_links") if isinstance(entry.get("_links"), Mapping) else {}
    web = links.get("web") if isinstance(links.get("web"), Mapping) else {}
    repo_obj = entry.get("repository") if isinstance(entry.get("repository"), Mapping) else {}
    repo_name = str(repo_obj.get("name") or target.repo or "")
    fallback_url = (
        f"{target.project_base}/_git/{quote(repo_name, safe='')}/pullrequest/{raw_id}"
        if target.project and repo_name
        else ""
    )
    return PullRequestDetail(
        number=raw_id,
        url=_clean_issue_url(
            web.get("href") or fallback_url,
            project_values=project_values,
            extra_secrets=extra_secrets,
        ),
        title=_clean_text(
            entry.get("title"), single_line=True, project_values=project_values, extra_secrets=extra_secrets
        ),
        body=_clean_text(entry.get("description"), project_values=project_values, extra_secrets=extra_secrets),
        state=state,
        is_draft=is_draft,
        head=_clean_text(
            _strip_ref_prefix(entry.get("sourceRefName")),
            single_line=True,
            project_values=project_values,
            extra_secrets=extra_secrets,
        ),
        base=_clean_text(
            _strip_ref_prefix(entry.get("targetRefName")),
            single_line=True,
            project_values=project_values,
            extra_secrets=extra_secrets,
        ),
        head_sha=head_sha,
        author=_author(entry.get("createdBy"), project_values=project_values, extra_secrets=extra_secrets),
        failed=failed if state == "open" else 0,
        waits_for=_waits_for(
            state=state,
            is_draft=is_draft,
            mergeable=mergeable,
            pending=pending,
            changes_requested=changes_requested,
            reviewers_raw=reviewers_raw,
        ),
        unresolved_comments=unresolved,
        checks=check_list if state == "open" else [],
        threads=thread_list,
        reviewers=reviewers,
        auto_merge=bool(entry.get("autoCompleteSetBy")),
        mergeable=mergeable,
        # git_work.HostKind only allows github, gitlab, and forgejo today.
        host=None,
        updated_at=(
            _clean_text(
                entry.get("closedDate") or entry.get("creationDate"),
                single_line=True,
                project_values=project_values,
                extra_secrets=extra_secrets,
            )
            or None
        ),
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


def _extract_error_detail(body: bytes, *, project_values: Values | None, extra_secrets: tuple[str, ...]) -> str:
    if not body:
        return ""
    text = body.decode("utf-8", "replace")
    try:
        parsed = json.loads(text)
    except ValueError:
        return _clean_raw_error(text, project_values=project_values, extra_secrets=extra_secrets)
    if isinstance(parsed, Mapping):
        message = parsed.get("message") or parsed.get("error") or parsed.get("value")
        if isinstance(message, str):
            return _clean_raw_error(message, project_values=project_values, extra_secrets=extra_secrets)
    return _clean_raw_error(text, project_values=project_values, extra_secrets=extra_secrets)


def _remember_token(secret: str) -> None:
    if secret:
        host_keys.VALUES.remember("TRACKER_TOKEN", secret)
        set_global_source("hosts_trackers", host_keys.VALUES)


def _pat_header(token: str) -> _Auth:
    encoded = base64.b64encode(f":{token}".encode("utf-8")).decode("ascii")
    _remember_token(token)
    _remember_token(encoded)
    return _Auth(header=f"Basic {encoded}", secrets=(token, encoded))


def _project_id_from_pr(entry: Mapping[str, Any]) -> str | None:
    repo_obj = entry.get("repository") if isinstance(entry.get("repository"), Mapping) else {}
    proj_obj = repo_obj.get("project") if isinstance(repo_obj.get("project"), Mapping) else {}
    raw = str(proj_obj.get("id") or "").strip()
    return raw if _UUID_RE.fullmatch(raw) else None


def _check_clean_labels(labels: list[str] | None) -> list[str]:
    cleaned: list[str] = []
    for raw in labels or []:
        label = check_label(raw)
        if ";" in label:
            raise HostProblem(words.host_missing_field("a valid label"))
        refuse_host_secrets(label, what="issue", where="labels")
        if label not in cleaned:
            cleaned.append(label)
    return cleaned


class AzureDevOpsHost(Host):
    priority = 50
    kind: Any = AZURE_DEVOPS_ID
    cli = "az"
    name = "Azure DevOps"
    login_command = "az login"
    supports_issues = True
    supports_pull_requests = True
    auth_kind = "cli"

    def __init__(
        self,
        *,
        url: str = AZURE_DEVOPS_DEFAULT_URL,
        project: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        allow_loopback: bool = False,
    ) -> None:
        origin_url, path_prefix, bound_project, bound_repo = _parse_binding(url, project)
        self._origin_url = origin_url
        self._path_prefix = path_prefix
        self._project = bound_project
        self._repo = bound_repo
        self._transport = transport
        self._resolver = resolver
        self._allow_loopback = allow_loopback

    def matches_remote(self, url: str) -> bool:
        return _parse_ado_remote(url) is not None

    def for_project(self, url: str | None, project: str | None) -> AzureDevOpsHost:
        if not url and not project:
            return self
        keep_prefix = not project or "/" not in project.strip().strip("/")
        effective_url = url if url else (f"{self._origin_url}{self._path_prefix}" if keep_prefix else self._origin_url)
        effective_project = project if project is not None else self._project
        origin_url, path_prefix, bound_project, bound_repo = _parse_binding(effective_url, effective_project)
        if (
            origin_url == self._origin_url
            and path_prefix == self._path_prefix
            and bound_project == self._project
            and bound_repo == self._repo
        ):
            return self
        return self._clone(origin_url, path_prefix, bound_project, bound_repo)

    def _clone(self, origin_url: str, path_prefix: str, project: str | None, repo: str | None) -> AzureDevOpsHost:
        clone = AzureDevOpsHost(
            transport=self._transport,
            resolver=self._resolver,
            allow_loopback=self._allow_loopback,
        )
        clone._origin_url = origin_url
        clone._path_prefix = path_prefix
        clone._project = project
        clone._repo = repo
        return clone

    async def _remote_target(self, folder: str) -> _Target | None:
        if not folder or not os.path.isdir(folder):
            return None
        try:
            branch = await git_work.current_branch(folder)
            server = await git_work._remote_of(folder, branch)
            raw = await git_run.ask(folder, "remote", "get-url", server or "origin")
        except (GitProblem, OSError):
            return None
        if not raw:
            return None
        bound_host = urlsplit(self._origin_url).hostname
        return _parse_ado_remote(raw, allowed_host=bound_host)

    async def _target(self, folder: str, *, need_repo: bool = False) -> _Target:
        remote = await self._remote_target(folder)
        if self._project:
            repo = self._repo
            if (
                need_repo
                and not repo
                and remote is not None
                and remote.origin_url.lower() == self._origin_url.lower()
                and remote.path_prefix.lower() == self._path_prefix.lower()
                and remote.project
                and remote.project.lower() == self._project.lower()
            ):
                repo = remote.repo
            if need_repo and not repo:
                raise HostProblem(_NO_REPO)
            return _Target(self._origin_url, self._path_prefix, self._project, repo)
        if remote is not None:
            return remote
        if need_repo:
            raise HostProblem(_NO_REPO)
        raise HostProblem(_NO_PROJECT)

    async def _az_account(self, folder: str) -> tuple[bool, str | None]:
        if not await cli_installed(self.cli):
            return False, None
        try:
            code, out, _ = await git_run.run([self.cli, "account", "show", "--output", "json"], folder, limit=15)
        except (FileNotFoundError, GitProblem, OSError):
            return False, None
        if code != 0:
            return True, None
        try:
            parsed = json.loads(out)
        except ValueError:
            return True, None
        if not isinstance(parsed, Mapping):
            return True, None
        user = parsed.get("user") if isinstance(parsed.get("user"), Mapping) else {}
        name = str(user.get("name") or "").strip()
        return True, name or None

    async def _az_token(self, folder: str, requested_account: str | None) -> _Auth:
        installed, active = await self._az_account(folder)
        if not installed:
            raise HostAuthError(_NOT_SIGNED_IN)
        if not active:
            raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
        if requested_account and active.lower() != requested_account.lower():
            raise HostAuthError(
                words.host_account_mismatch(self.name, requested_account, active, self.login_command)
            )
        try:
            code, out, err = await git_run.run(
                [self.cli, "account", "get-access-token", "--resource", AZURE_DEVOPS_RESOURCE, "--output", "json"],
                folder,
                limit=15,
            )
        except FileNotFoundError as exc:
            raise HostProblem(words.host_not_installed(self.name, self.cli)) from exc
        except GitProblem as exc:
            raise HostProblem(words.host_action_failed(self.name, "read sign-in token", _clean_raw_error(str(exc)))) from exc
        if code != 0:
            detail = _clean_raw_error(err or out)
            if is_auth_error(f"{err}\n{out}"):
                raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
            raise HostProblem(words.host_action_failed(self.name, "read sign-in token", detail))
        try:
            parsed = json.loads(out)
        except ValueError as exc:
            raise HostProblem(words.host_invalid_reply(self.cli)) from exc
        token = str(parsed.get("accessToken") or "").strip() if isinstance(parsed, Mapping) else ""
        if not token:
            raise HostAuthError(words.host_not_signed_in(self.name, self.login_command))
        _remember_token(token)
        return _Auth(header=f"Bearer {token}", secrets=(token,), account=active)

    def _keychain_token(self, origin_url: str, account: str | None) -> _Auth | None:
        try:
            token = host_keys.keys.token(self.id, origin_url, account)
        except (KeychainError, ValueError):
            return None
        if not token:
            return None
        auth = _pat_header(token)
        return _Auth(header=auth.header, secrets=auth.secrets, account=account)

    async def _auth(self, folder: str, origin_url: str, account: str | None) -> _Auth:
        requested = check_account(account)
        if stored := self._keychain_token(origin_url, requested):
            return stored
        if self.id in host_keys.keys.unavailable:
            if not await cli_installed(self.cli):
                raise HostProblem(host_keys.LOCKED)
            try:
                return await self._az_token(folder, requested)
            except HostAuthError:
                raise HostProblem(host_keys.LOCKED) from None
        return await self._az_token(folder, requested)

    async def status(self, folder: str, *, account: str | None = None) -> HostStatus:
        requested = check_account(account)
        remote = await self._remote_target(folder)
        origin_url = self._origin_url if self._project or remote is None else remote.origin_url
        if self._keychain_token(origin_url, requested) is not None:
            installed = await cli_installed(self.cli)
            return HostStatus(
                kind=None,
                cli=self.cli,
                installed=installed,
                signed_in=True,
                account=requested,
                username=requested,
                accounts=[requested] if requested else [],
            )
        installed, active = await self._az_account(folder)
        if not installed:
            return HostStatus(kind=None, cli=self.cli, installed=False, signed_in=False)
        if not active:
            return HostStatus(kind=None, cli=self.cli, installed=True, signed_in=False)
        signed_in = requested is None or active.lower() == requested.lower()
        shown = active if signed_in else None
        return HostStatus(
            kind=None,
            cli=self.cli,
            installed=True,
            signed_in=signed_in,
            account=shown,
            username=shown,
            accounts=[active],
        )

    async def _request(
        self,
        method: str,
        url: str,
        *,
        auth: _Auth,
        action: str,
        project_values: Values | None,
        json_body: Any = None,
        content_type: str = "application/json",
        expect_json: bool = True,
        allow_not_found: bool = False,
        conflict_as_head_moved: int | None = None,
    ) -> tuple[int, Any]:
        headers = {
            "Authorization": auth.header,
            "Accept": "application/json" if expect_json else "text/plain",
        }
        payload: bytes | None = None
        if json_body is not None:
            headers["Content-Type"] = content_type
            payload = json.dumps(json_body).encode("utf-8")
        client = make_http_client(timeout=_REQUEST_TIMEOUT, transport=self._transport)
        location = ""
        try:
            checked = await validate_outbound_url(
                url,
                allow_loopback=self._allow_loopback,
                require_https=True,
                resolver=self._resolver,
            )
            send_url, req_headers, extensions = _prepare_pinned_request(checked, headers)
            async with client.stream(
                method,
                send_url,
                headers=req_headers,
                content=payload,
                extensions=extensions,
                follow_redirects=False,
            ) as response:
                status = response.status_code
                raw_type = (response.headers.get("content-type") or "").lower()
                location = response.headers.get("location") or ""
                raw_body = await read_limited_body(response, MAX_HTTP_BODY_BYTES)
        except McpSsrfError as exc:
            raise HostProblem(_clean_raw_error(str(exc), project_values=project_values, extra_secrets=auth.secrets)) from None
        except McpError as exc:
            raise HostProblem(
                words.host_action_failed(
                    self.name,
                    action,
                    _clean_raw_error(str(exc), project_values=project_values, extra_secrets=auth.secrets),
                )
            ) from None
        except httpx.HTTPError as exc:
            raise HostProblem(
                words.host_action_failed(
                    self.name,
                    action,
                    _clean_raw_error(str(exc), project_values=project_values, extra_secrets=auth.secrets),
                )
            ) from None
        finally:
            await client.aclose()

        # Azure DevOps answers expired or invalid tokens with 203 or a redirect to sign-in.
        if status in (203, 401, 403):
            raise HostAuthError(_NOT_SIGNED_IN)
        if status in (301, 302, 303, 307, 308):
            loc_parts = urlsplit(location) if location else None
            loc_host = (loc_parts.hostname or "").lower() if loc_parts else ""
            loc_path = (loc_parts.path or "").lower() if loc_parts else ""
            if not location or _SIGNIN_HOST_RE.search(loc_host) or "/_signin" in loc_path:
                raise HostAuthError(_NOT_SIGNED_IN)
            raise HostProblem(words.host_action_failed(self.name, action, f"redirect refused (HTTP {status})"))
        if status == 404:
            if allow_not_found:
                return status, None
            detail = _extract_error_detail(raw_body, project_values=project_values, extra_secrets=auth.secrets)
            raise HostNotFound(words.host_action_failed(self.name, action, detail))
        if status == 409 and conflict_as_head_moved is not None:
            raise HostConflict(words.host_head_moved(conflict_as_head_moved))
        if status >= 400:
            detail = _extract_error_detail(raw_body, project_values=project_values, extra_secrets=auth.secrets)
            if is_auth_error(detail):
                raise HostAuthError(_NOT_SIGNED_IN)
            if is_not_found_error(detail):
                if allow_not_found:
                    return status, None
                raise HostNotFound(words.host_action_failed(self.name, action, detail))
            if conflict_as_head_moved is not None and "commit" in detail.lower():
                raise HostConflict(words.host_head_moved(conflict_as_head_moved))
            raise HostProblem(words.host_action_failed(self.name, action, detail))
        if not raw_body:
            return status, ({} if expect_json else "")
        if not expect_json:
            return status, raw_body.decode("utf-8", "replace")
        if "html" in raw_type:
            raise HostAuthError(_NOT_SIGNED_IN)
        try:
            return status, json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HostProblem(_INVALID_REPLY) from None

    async def _current_user_id(
        self,
        target: _Target,
        *,
        auth: _Auth,
        project_values: Values | None,
        action: str,
    ) -> str:
        _, data = await self._request(
            "GET",
            f"{target.api_base}/_apis/connectionData?api-version={CONNECTION_API_VERSION}",
            auth=auth,
            action=action,
            project_values=project_values,
        )
        user = data.get("authenticatedUser") if isinstance(data, Mapping) else None
        user_id = str(user.get("id") or "").strip() if isinstance(user, Mapping) else ""
        if not _UUID_RE.fullmatch(user_id):
            raise HostProblem(_INVALID_REPLY)
        return user_id

    async def _fetch_threads(
        self,
        target: _Target,
        number: int,
        *,
        auth: _Auth,
        project_values: Values | None,
    ) -> list[ReviewThread]:
        try:
            _, data = await self._request(
                "GET",
                f"{target.repo_base}/pullRequests/{number}/threads?api-version={API_VERSION}",
                auth=auth,
                action=f"read threads on pull request {number}",
                project_values=project_values,
            )
        except HostAuthError:
            raise
        except HostProblem:
            logger.info("Azure DevOps threads not read for PR %s", number)
            return []
        return (
            _read_threads(data, project_values=project_values, extra_secrets=auth.secrets)
            if isinstance(data, Mapping)
            else []
        )

    async def _fetch_policies(
        self,
        target: _Target,
        project_id: str,
        number: int,
        *,
        auth: _Auth,
        project_values: Values | None,
    ) -> list[CheckItem]:
        artifact = quote(f"vstfs:///CodeReview/CodeReviewId/{project_id}/{number}", safe="")
        try:
            _, data = await self._request(
                "GET",
                f"{target.project_base}/_apis/policy/evaluations?artifactId={artifact}&api-version={POLICY_API_VERSION}",
                auth=auth,
                action=f"read policies on pull request {number}",
                project_values=project_values,
            )
        except HostAuthError:
            raise
        except HostProblem:
            logger.info("Azure DevOps policies not read for PR %s", number)
            return []
        return (
            _read_policies(data, target=target, project_values=project_values, extra_secrets=auth.secrets)
            if isinstance(data, Mapping)
            else []
        )

    async def _view_request_raw(
        self,
        folder: str,
        ref: str | int,
        *,
        tip: str | None = None,
        account: str | None = None,
        include_threads: bool = False,
        include_policies: bool = True,
    ) -> tuple[PullRequestDetail, Mapping[str, Any]] | None:
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        raw_pr: Mapping[str, Any] | None = None
        if isinstance(ref, int) or str(ref).isdigit():
            number = check_number(int(ref))
            status, data = await self._request(
                "GET",
                f"{target.repo_base}/pullRequests/{number}?api-version={API_VERSION}",
                auth=auth,
                action=f"read pull request {number}",
                project_values=project_values,
                allow_not_found=True,
            )
            if status == 404 or not isinstance(data, Mapping):
                return None
            raw_pr = data
        else:
            branch = check_ref(str(ref))
            full_ref = branch if branch.startswith("refs/heads/") else f"refs/heads/{branch}"
            for pr_status in ("active", "completed", "abandoned"):
                query = urlencode(
                    {
                        "searchCriteria.sourceRefName": full_ref,
                        "searchCriteria.status": pr_status,
                        "$top": "1",
                        "api-version": API_VERSION,
                    }
                )
                _, data = await self._request(
                    "GET",
                    f"{target.repo_base}/pullRequests?{query}",
                    auth=auth,
                    action=f"read pull request for {branch}",
                    project_values=project_values,
                    allow_not_found=True,
                )
                items = data.get("value") if isinstance(data, Mapping) else None
                if isinstance(items, list) and items and isinstance(items[0], Mapping):
                    raw_pr = items[0]
                    break
            if raw_pr is None:
                return None
        try:
            detail = _read_pr(
                raw_pr,
                target=target,
                tip=tip,
                project_values=project_values,
                extra_secrets=auth.secrets,
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HostProblem(_INVALID_REPLY) from None
        if detail is None or detail.state != "open" or (not include_policies and not include_threads):
            return detail, raw_pr
        checks: list[CheckItem] = []
        if include_policies and (project_id := _project_id_from_pr(raw_pr)):
            checks = await self._fetch_policies(target, project_id, detail.number, auth=auth, project_values=project_values)
        threads: list[ReviewThread] = []
        if include_threads:
            threads = await self._fetch_threads(target, detail.number, auth=auth, project_values=project_values)
        reviewers_raw = [r for r in raw_pr.get("reviewers") or [] if isinstance(r, Mapping)]
        changes_requested = any(
            isinstance(r.get("vote"), int) and not isinstance(r.get("vote"), bool) and r["vote"] < 0
            for r in reviewers_raw
        )
        detail.checks = checks
        detail.failed = sum(item.state == "failed" for item in checks)
        detail.threads = threads
        detail.unresolved_comments = sum(not thread.resolved for thread in threads)
        detail.waits_for = _waits_for(
            state=detail.state,
            is_draft=detail.is_draft,
            mergeable=detail.mergeable,
            pending=any(item.state == "pending" for item in checks),
            changes_requested=changes_requested,
            reviewers_raw=reviewers_raw,
        )
        return detail, raw_pr

    async def view_request(
        self,
        folder: str,
        ref: str | int,
        *,
        tip: str | None = None,
        account: str | None = None,
        include_threads: bool = False,
    ) -> PullRequestDetail | None:
        found = await self._view_request_raw(
            folder,
            ref,
            tip=tip,
            account=account,
            include_threads=include_threads,
            include_policies=True,
        )
        return found[0] if found is not None else None

    async def _require_head_raw(
        self,
        folder: str,
        number: int,
        head_sha: str | None,
        *,
        account: str | None = None,
    ) -> tuple[PullRequestDetail, Mapping[str, Any]]:
        check_number(number)
        found = await self._view_request_raw(
            folder,
            number,
            account=account,
            include_threads=False,
            include_policies=False,
        )
        if found is None:
            raise HostNotFound(words.host_request_not_found(self.name, number))
        current, raw_pr = found
        if head_sha is not None and current.head_sha != head_sha:
            raise HostConflict(words.host_head_moved(number))
        return current, raw_pr

    async def require_head(
        self,
        folder: str,
        number: int,
        head_sha: str | None,
        *,
        account: str | None = None,
    ) -> PullRequestDetail:
        current, _ = await self._require_head_raw(folder, number, head_sha, account=account)
        return current

    async def check_logs(
        self, folder: str, detail: PullRequestDetail, *, account: str | None = None
    ) -> str:
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        failed = [check for check in detail.checks if check.state == "failed"]
        if not failed:
            return ""
        chunks: list[str] = []
        sep = "\n\n"
        remaining = max(0, MAX_LOG_CHARS - max(0, len(failed) - 1) * len(sep))
        for index, check in enumerate(failed):
            left = len(failed) - index
            label = f"{check.workflow} / {check.name}" if check.workflow else check.name
            header = _clean_log_text(
                f"- {label} ({check.conclusion or 'failed'})",
                project_values=project_values,
                extra_secrets=auth.secrets,
            )
            share = max(0, remaining // left)
            body_budget = max(0, share - len(header) - 2)
            excerpt = ""
            if body_budget > 0 and check.run_id and check.run_id.isdigit():
                excerpt = await self._build_failure_tail(
                    target, check.run_id, auth=auth, project_values=project_values, limit=body_budget
                )
            chunk = f"{header}:\n{excerpt}" if excerpt else header
            if len(chunk) > remaining:
                chunk = _tail_lines(chunk, remaining) if remaining > 0 else ""
            chunks.append(chunk)
            remaining = max(0, remaining - len(chunk))
        return sep.join(part for part in chunks if part)

    async def _build_failure_tail(
        self,
        target: _Target,
        build_id: str,
        *,
        auth: _Auth,
        project_values: Values | None,
        limit: int,
    ) -> str:
        try:
            _, data = await self._request(
                "GET",
                f"{target.project_base}/_apis/build/builds/{build_id}/timeline?api-version={API_VERSION}",
                auth=auth,
                action=f"read build {build_id}",
                project_values=project_values,
            )
        except HostAuthError:
            raise
        except HostProblem:
            return ""
        records = data.get("records") if isinstance(data, Mapping) else None
        if not isinstance(records, list):
            return ""
        issue_lines: list[str] = []
        log_chunks: list[str] = []
        fetched_logs = 0
        for rec in records:
            if not isinstance(rec, Mapping):
                continue
            if str(rec.get("result") or "").lower() != "failed":
                continue
            for issue in rec.get("issues") or []:
                if isinstance(issue, Mapping) and issue.get("message"):
                    cleaned_issue = _clean_log_text(
                        str(issue["message"]), project_values=project_values, extra_secrets=auth.secrets
                    )
                    if cleaned_issue:
                        issue_lines.append(" ".join(cleaned_issue.splitlines()))
            log_obj = rec.get("log") if isinstance(rec.get("log"), Mapping) else {}
            log_id = log_obj.get("id")
            if fetched_logs < _MAX_LOG_TASKS and isinstance(log_id, int) and not isinstance(log_id, bool) and log_id > 0:
                fetched_logs += 1
                try:
                    _, raw_log = await self._request(
                        "GET",
                        f"{target.project_base}/_apis/build/builds/{build_id}/logs/{log_id}?api-version={API_VERSION}",
                        auth=auth,
                        action=f"read build log {log_id}",
                        project_values=project_values,
                        expect_json=False,
                    )
                except HostAuthError:
                    raise
                except HostProblem:
                    raw_log = ""
                if isinstance(raw_log, str) and raw_log.strip():
                    window = max(limit * 4, 16_000)
                    raw_tail = _tail_lines(raw_log, window) if len(raw_log) > window else raw_log
                    cleaned_log = _clean_log_text(
                        raw_tail, project_values=project_values, extra_secrets=auth.secrets
                    )
                    if cleaned_log:
                        log_chunks.append(cleaned_log)
        issue_text = "\n".join(issue_lines)
        log_text = "\n".join(log_chunks)
        if issue_text and log_text:
            issue_budget = min(len(issue_text), max(1, limit // 3))
            if len(issue_text) > issue_budget:
                issue_text = _tail_lines(issue_text, issue_budget)
            log_budget = max(0, limit - len(issue_text) - 1)
            log_text = _tail_lines(log_text, log_budget)
            return f"{issue_text}\n{log_text}" if log_text else issue_text
        if log_text:
            return _tail_lines(log_text, limit)
        return _tail_lines(issue_text, limit)

    async def list_requests(
        self,
        folder: str,
        *,
        view: RequestView = "open",
        page: int = 1,
        page_size: int = PAGE_SIZE,
        account: str | None = None,
    ) -> PullRequestPage:
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        params: dict[str, str] = {
            "searchCriteria.status": "active",
            "$skip": str((safe_page - 1) * safe_size),
            "$top": str(safe_size + 1),
            "api-version": API_VERSION,
        }
        if view in ("mine", "review"):
            user_id = await self._current_user_id(
                target, auth=auth, project_values=project_values, action="list pull requests"
            )
            params["searchCriteria.creatorId" if view == "mine" else "searchCriteria.reviewerId"] = user_id
        _, data = await self._request(
            "GET",
            f"{target.repo_base}/pullRequests?{urlencode(params)}",
            auth=auth,
            action="list pull requests",
            project_values=project_values,
        )
        raw_items = data.get("value") if isinstance(data, Mapping) else None
        if not isinstance(raw_items, list):
            raise HostProblem(_INVALID_REPLY)
        items: list[PullRequestSummary] = []
        for entry in raw_items:
            if not isinstance(entry, Mapping):
                continue
            try:
                detail = _read_pr(entry, target=target, project_values=project_values, extra_secrets=auth.secrets)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if detail is not None:
                items.append(_to_summary(detail))
        page_items, has_more = slice_page(items, safe_page, safe_size, offset_applied=True)
        return PullRequestPage(requests=page_items, page=safe_page, has_more=has_more, host=None)

    async def merge_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        squash: bool = False,
        account: str | None = None,
    ) -> None:
        current = await self.require_head(folder, number, head_sha, account=account)
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        body: dict[str, Any] = {
            "status": "completed",
            "completionOptions": {"mergeStrategy": "squash" if squash else "noFastForward"},
        }
        commit_id = head_sha or current.head_sha
        if commit_id:
            body["lastMergeSourceCommit"] = {"commitId": commit_id}
        await self._request(
            "PATCH",
            f"{target.repo_base}/pullRequests/{number}?api-version={API_VERSION}",
            auth=auth,
            action=f"merge pull request {number}",
            project_values=project_values,
            json_body=body,
            conflict_as_head_moved=number,
        )

    async def set_ready(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        await self._request(
            "PATCH",
            f"{target.repo_base}/pullRequests/{number}?api-version={API_VERSION}",
            auth=auth,
            action=f"mark pull request {number} ready",
            project_values=project_values,
            json_body={"isDraft": False},
        )

    async def close_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        await self.require_head(folder, number, head_sha, account=account)
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        await self._request(
            "PATCH",
            f"{target.repo_base}/pullRequests/{number}?api-version={API_VERSION}",
            auth=auth,
            action=f"close pull request {number}",
            project_values=project_values,
            json_body={"status": "abandoned"},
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
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        await self._request(
            "PATCH",
            f"{target.repo_base}/pullRequests/{number}?api-version={API_VERSION}",
            auth=auth,
            action=f"reopen pull request {number}",
            project_values=project_values,
            json_body={"status": "active"},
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
        await self.require_head(folder, number, head_sha, account=account)
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        if enabled:
            user_id = await self._current_user_id(
                target,
                auth=auth,
                project_values=project_values,
                action=f"enable auto-merge on pull request {number}",
            )
            payload: dict[str, Any] = {
                "autoCompleteSetBy": {"id": user_id},
                "completionOptions": {"mergeStrategy": "squash" if squash else "noFastForward"},
            }
            action = f"enable auto-merge on pull request {number}"
        else:
            payload = {"autoCompleteSetBy": {"id": _ZERO_GUID}}
            action = f"disable auto-merge on pull request {number}"
        await self._request(
            "PATCH",
            f"{target.repo_base}/pullRequests/{number}?api-version={API_VERSION}",
            auth=auth,
            action=action,
            project_values=project_values,
            json_body=payload,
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
        if not clean_thread.isdigit():
            raise HostProblem(words.host_missing_field("a valid comment thread"))
        clean_body = check_non_empty(body, what="a reply")
        refuse_host_secrets(clean_body, what="pull request", where="reply")
        await self.require_head(folder, number, head_sha, account=account)
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        if project_values is not None and project_values.out_of(clean_body) != clean_body:
            raise HostProblem(words.host_secret_in_text("pull request", "reply"))
        await self._request(
            "POST",
            f"{target.repo_base}/pullRequests/{number}/threads/{clean_thread}/comments?api-version={API_VERSION}",
            auth=auth,
            action=f"reply on pull request {number}",
            project_values=project_values,
            json_body={"content": clean_body, "commentType": 1},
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
        clean_reviewers = list(dict.fromkeys(_check_reviewer(r).lower() for r in reviewers if r.strip()))
        if not clean_reviewers:
            raise HostProblem(words.host_missing_field("at least 1 reviewer"))
        _, raw_pr = await self._require_head_raw(folder, number, head_sha, account=account)
        existing_ids = {
            str(r.get("id") or "").strip().lower()
            for r in raw_pr.get("reviewers") or []
            if isinstance(r, Mapping) and r.get("id")
        }
        new_reviewers = [r for r in clean_reviewers if r not in existing_ids]
        if not new_reviewers:
            return
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        for reviewer in new_reviewers:
            await self._request(
                "PUT",
                f"{target.repo_base}/pullRequests/{number}/reviewers/{quote(reviewer, safe='')}?api-version={API_VERSION}",
                auth=auth,
                action=f"update reviewers on pull request {number}",
                project_values=project_values,
                json_body={"vote": 0},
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
        target = await self._target(folder, need_repo=True)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        full_ref = clean_base if clean_base.startswith("refs/heads/") else f"refs/heads/{clean_base}"
        await self._request(
            "PATCH",
            f"{target.repo_base}/pullRequests/{number}?api-version={API_VERSION}",
            auth=auth,
            action=f"retarget pull request {number}",
            project_values=project_values,
            json_body={"targetRefName": full_ref},
        )

    async def link_pr(
        self,
        folder: str,
        number: int | str,
        url: str,
        *,
        account: str | None = None,
    ) -> None:
        checked = check_number(int(number) if isinstance(number, str) and number.isdigit() else number, what="work item")
        cleaned_url = _check_pr_url(url)
        target = await self._target(folder, need_repo=False)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        if project_values is not None and project_values.out_of(cleaned_url) != cleaned_url:
            raise HostProblem(words.host_secret_in_text("issue", "link"))
        await self._request(
            "POST",
            f"{target.project_base}/_apis/wit/workitems/{checked}/comments?api-version={COMMENTS_API_VERSION}",
            auth=auth,
            action="link the pull request",
            project_values=project_values,
            json_body={"text": f"Pull request: {cleaned_url}"},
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
        cleaned_query = query.strip()
        refuse_host_secrets(cleaned_query, what="issue", where="search")
        target = await self._target(folder, need_repo=False)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        if cleaned_query and project_values is not None and project_values.out_of(cleaned_query) != cleaned_query:
            raise HostProblem(words.host_secret_in_text("issue", "search"))
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        project_sql = _check_wiql_text(target.project or "", what="a valid Azure DevOps project")
        clauses = [f"[System.TeamProject] = '{project_sql}'"]
        closed_sql = ", ".join(f"'{name}'" for name in ("Closed", "Done", "Resolved", "Removed"))
        if state == "open":
            clauses.append(f"[System.State] NOT IN ({closed_sql})")
        elif state == "closed":
            clauses.append(f"[System.State] IN ({closed_sql})")
        if cleaned_query:
            q_sql = _check_wiql_text(cleaned_query, what="a valid search")
            clauses.append(f"([System.Title] CONTAINS '{q_sql}' OR [System.Description] CONTAINS '{q_sql}')")
        start = (safe_page - 1) * safe_size
        top = min(_MAX_WIQL_ITEMS, start + safe_size + 1)
        wiql = f"SELECT [System.Id] FROM WorkItems WHERE {' AND '.join(clauses)} ORDER BY [System.ChangedDate] DESC"
        _, wiql_data = await self._request(
            "POST",
            f"{target.project_base}/_apis/wit/wiql?$top={top}&api-version={API_VERSION}",
            auth=auth,
            action="list work items",
            project_values=project_values,
            json_body={"query": wiql},
        )
        raw_refs = wiql_data.get("workItems") if isinstance(wiql_data, Mapping) else None
        if not isinstance(raw_refs, list):
            raise HostProblem(_INVALID_REPLY)
        all_ids = [
            item["id"]
            for item in raw_refs
            if isinstance(item, Mapping)
            and isinstance(item.get("id"), int)
            and not isinstance(item.get("id"), bool)
            and item["id"] > 0
        ]
        slice_ids = all_ids[start : start + safe_size]
        has_more = len(all_ids) > start + safe_size
        if not slice_ids:
            return IssuePage(tracker=AZURE_DEVOPS_ID, issues=[], page=safe_page, has_more=False, host=None)
        _, batch_data = await self._request(
            "POST",
            f"{target.project_base}/_apis/wit/workitemsbatch?api-version={API_VERSION}",
            auth=auth,
            action="read work items",
            project_values=project_values,
            json_body={
                "ids": slice_ids,
                "fields": [
                    "System.Id",
                    "System.Title",
                    "System.State",
                    "System.Description",
                    "System.Tags",
                    "System.CreatedBy",
                    "System.ChangedDate",
                ],
            },
        )
        raw_items = batch_data.get("value") if isinstance(batch_data, Mapping) else None
        if not isinstance(raw_items, list):
            raise HostProblem(_INVALID_REPLY)
        by_id: dict[int, Issue] = {}
        for entry in raw_items:
            if not isinstance(entry, Mapping):
                continue
            try:
                issue = _read_issue(entry, target=target, project_values=project_values, extra_secrets=auth.secrets)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if isinstance(issue.number, int):
                by_id[issue.number] = issue
        # Preserve WIQL ChangedDate ordering.
        ordered = [by_id[item_id] for item_id in slice_ids if item_id in by_id]
        return IssuePage(
            tracker=AZURE_DEVOPS_ID,
            issues=ordered,
            page=safe_page,
            has_more=has_more,
            host=None,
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
        clean_title = check_non_empty(title, what="an issue title")
        clean_labels = _check_clean_labels(labels)
        refuse_host_secrets(clean_title, what="issue", where="title")
        refuse_host_secrets(body, what="issue", where="body")
        target = await self._target(folder, need_repo=False)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        if project_values is not None:
            if project_values.out_of(clean_title) != clean_title:
                raise HostProblem(words.host_secret_in_text("issue", "title"))
            if body and project_values.out_of(body) != body:
                raise HostProblem(words.host_secret_in_text("issue", "body"))
            if any(project_values.out_of(lbl) != lbl for lbl in clean_labels):
                raise HostProblem(words.host_secret_in_text("issue", "labels"))
        ops: list[dict[str, Any]] = [
            {"op": "add", "path": "/fields/System.Title", "value": clean_title},
        ]
        if body:
            ops.append({"op": "add", "path": "/fields/System.Description", "value": body})
        if clean_labels:
            ops.append({"op": "add", "path": "/fields/System.Tags", "value": "; ".join(clean_labels)})
        _, data = await self._request(
            "POST",
            f"{target.project_base}/_apis/wit/workitems/$Task?api-version={API_VERSION}",
            auth=auth,
            action="create the work item",
            project_values=project_values,
            json_body=ops,
            content_type="application/json-patch+json",
        )
        if not isinstance(data, Mapping):
            raise HostProblem(_INVALID_REPLY)
        try:
            return _read_issue(data, target=target, project_values=project_values, extra_secrets=auth.secrets)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HostProblem(_INVALID_REPLY) from None

    async def _resolve_work_item_state(
        self,
        target: _Target,
        work_item_type: str,
        desired: Literal["open", "closed"],
        *,
        auth: _Auth,
        project_values: Values | None,
    ) -> str:
        safe_type = _check_segment(work_item_type, allow_encoded_space=True)
        _, state_data = await self._request(
            "GET",
            f"{target.project_base}/_apis/wit/workitemtypes/{quote(safe_type, safe='')}/states?api-version={API_VERSION}",
            auth=auth,
            action=f"read states for {safe_type}",
            project_values=project_values,
        )
        raw_states = state_data.get("value") if isinstance(state_data, Mapping) else None
        if not isinstance(raw_states, list):
            raise HostProblem(_INVALID_REPLY)
        by_category: dict[str, list[str]] = {}
        for item in raw_states:
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("name") or "").strip()
            cat = str(item.get("category") or "").strip().lower()
            if name and cat:
                by_category.setdefault(cat, []).append(name)
        wanted = ("completed",) if desired == "closed" else ("proposed", "inprogress", "resolved")
        for cat in wanted:
            if cat in by_category:
                return by_category[cat][0]
        raise HostProblem(_INVALID_REPLY)

    async def update_issue(
        self,
        folder: str,
        number: int | str,
        *,
        state: Literal["open", "closed"] | None = None,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue:
        checked = check_number(int(number) if isinstance(number, str) and number.isdigit() else number, what="work item")
        if state is None and labels is None:
            raise HostProblem(words.host_missing_field("a state or label update"))
        clean_labels = _check_clean_labels(labels) if labels is not None else None
        target = await self._target(folder, need_repo=False)
        auth = await self._auth(folder, target.origin_url, account)
        project_values = await _load_values(folder)
        if clean_labels and project_values is not None and any(project_values.out_of(lbl) != lbl for lbl in clean_labels):
            raise HostProblem(words.host_secret_in_text("issue", "labels"))
        existing_fields: Mapping[str, Any] = {}
        if state is not None or clean_labels == []:
            _, raw_existing = await self._request(
                "GET",
                f"{target.project_base}/_apis/wit/workitems/{checked}?fields=System.WorkItemType,System.Tags&api-version={API_VERSION}",
                auth=auth,
                action=f"read work item {checked}",
                project_values=project_values,
            )
            if not isinstance(raw_existing, Mapping):
                raise HostProblem(_INVALID_REPLY)
            if isinstance(raw_existing.get("fields"), Mapping):
                existing_fields = raw_existing["fields"]
        ops: list[dict[str, Any]] = []
        if state is not None:
            work_item_type = str(existing_fields.get("System.WorkItemType") or "Task").strip()
            target_state = await self._resolve_work_item_state(
                target, work_item_type, state, auth=auth, project_values=project_values
            )
            ops.append({"op": "replace", "path": "/fields/System.State", "value": target_state})
        if clean_labels is not None:
            if clean_labels:
                ops.append({"op": "add", "path": "/fields/System.Tags", "value": "; ".join(clean_labels)})
            elif existing_fields.get("System.Tags"):
                ops.append({"op": "remove", "path": "/fields/System.Tags"})
        if not ops:
            _, full_data = await self._request(
                "GET",
                f"{target.project_base}/_apis/wit/workitems/{checked}?api-version={API_VERSION}",
                auth=auth,
                action=f"read work item {checked}",
                project_values=project_values,
            )
            if not isinstance(full_data, Mapping):
                raise HostProblem(_INVALID_REPLY)
            try:
                return _read_issue(full_data, target=target, project_values=project_values, extra_secrets=auth.secrets)
            except (KeyError, TypeError, ValueError, AttributeError):
                raise HostProblem(_INVALID_REPLY) from None
        _, data = await self._request(
            "PATCH",
            f"{target.project_base}/_apis/wit/workitems/{checked}?api-version={API_VERSION}",
            auth=auth,
            action=f"update work item {checked}",
            project_values=project_values,
            json_body=ops,
            content_type="application/json-patch+json",
        )
        if not isinstance(data, Mapping):
            raise HostProblem(_INVALID_REPLY)
        try:
            return _read_issue(data, target=target, project_values=project_values, extra_secrets=auth.secrets)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HostProblem(_INVALID_REPLY) from None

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
        del folder, name, visibility, account, owner, approved_hooks, skip_hooks
        # git_work.HostKind only permits github, gitlab, and forgejo today.
        raise HostNotSupported(_PUBLISH_UNSUPPORTED)


ADAPTER = AzureDevOpsHost()
