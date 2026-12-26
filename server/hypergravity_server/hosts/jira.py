"""Jira issue tracker adapter over REST API v3 with scoped Keychain tokens and ADF stripping."""

from __future__ import annotations

import asyncio
import base64
import html
import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlencode, urlsplit

import httpx

from .. import host_keys, tools_web, words
from .base import (
    BODY_EXCERPT_CHARS,
    PAGE_SIZE,
    Host,
    HostAuthError,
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
    RequestView,
    check_label,
    check_non_empty,
    clean_host_text,
    clean_url,
    refuse_host_secrets,
)

_REQUEST_TIMEOUT = 20.0
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_ADF_DEPTH = 32
_MAX_ADF_CHARS = 16_000
_MAX_SEARCH_PAGES = 20
_MAX_QUERY_CHARS = 200
_ISSUE_FIELDS: tuple[str, ...] = (
    "summary",
    "description",
    "status",
    "labels",
    "reporter",
    "creator",
    "updated",
)
_PROJECT_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,48}$")
_ISSUE_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,48}-[1-9][0-9]{0,17}$")
_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w.-]+$")
_DONE_NAMES = frozenset({"done", "closed", "resolved"})
_OPEN_NAMES = frozenset({"reopen", "reopened", "to do", "open", "backlog", "in progress"})
_SKIPPED_ADF_TYPES = frozenset({
    "media",
    "mediaSingle",
    "mediaGroup",
    "mediaInline",
    "extension",
    "bodiedExtension",
    "inlineExtension",
    "rule",
})
_BLOCK_ADF_TYPES = frozenset({
    "doc",
    "paragraph",
    "heading",
    "blockquote",
    "codeBlock",
    "panel",
    "expand",
    "nestedExpand",
    "layoutSection",
    "layoutColumn",
    "table",
    "bulletList",
    "orderedList",
    "taskList",
    "decisionList",
})
_INLINE_CONTAINER_ADF_TYPES = frozenset({"listItem", "taskItem", "decisionItem", "tableCell", "tableHeader"})

_NO_PULL_REQUESTS = "Jira tracks issues only. Use your Git host for pull requests."  # words: draft
_NEED_URL = "Set a Jira address for this project first."  # words: draft
_NEED_PROJECT = "Choose a Jira project key before creating issues."  # words: draft
_NEED_EMAIL = "Enter your Atlassian account email for Jira Cloud."  # words: draft
_NOT_SIGNED_IN = "Not signed in to Jira. Save a scoped API token in Settings, Trackers."  # words: draft
_AUTH_REJECTED = "Jira rejected the saved key. Update it in Settings, Trackers."  # words: draft
_INVALID_REPLY = "Couldn’t read the reply from Jira."  # words: draft
_REDIRECTED = "Jira redirected the request. Check the Jira address."  # words: draft
_RATE_LIMITED = "Jira rate-limited this request. Try again in a moment."  # words: draft
_TOO_LARGE = "Jira returned a response that was too large."  # words: draft
_NO_TRANSITION = "No matching Jira workflow transition is available for this issue."  # words: draft
_BAD_KEY = "an issue key like PAY-108"  # words: draft
_BAD_PROJECT = "a valid Jira project key"  # words: draft
_BAD_LABEL = "labels without spaces"  # words: draft


def _check_base_url(raw: str) -> str:
    cleaned = raw.strip().rstrip("/")
    if not cleaned or cleaned != tools_web.strip_invisible_unicode(cleaned):
        raise HostProblem(host_keys.INVALID)
    try:
        host_keys.origin(cleaned)
    except ValueError:
        raise HostProblem(host_keys.INVALID) from None
    parts = urlsplit(cleaned)
    if any(seg == ".." for seg in parts.path.split("/")):
        raise HostProblem(host_keys.INVALID)
    return cleaned


def _check_project_key(raw: str) -> str:
    cleaned = raw.strip()
    if not _PROJECT_KEY_RE.fullmatch(cleaned):
        raise HostProblem(words.host_missing_field(_BAD_PROJECT))
    return cleaned.upper()


def _format_adf_date(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text.isdigit():
        return ""
    try:
        return datetime.fromtimestamp(int(text) / 1000.0, tz=UTC).strftime("%Y-%m-%d")
    except (ValueError, OSError, OverflowError):
        return ""


def _card_url(attrs: Mapping[str, Any]) -> str:
    raw = attrs.get("url")
    if not isinstance(raw, str):
        return ""
    return clean_url(raw)


def _adf_walk(node: Any, depth: int, budget: list[int]) -> str:
    if budget[0] <= 0 or depth > _MAX_ADF_DEPTH or node is None:
        return ""
    if isinstance(node, str):
        chunk = node[: budget[0]]
        budget[0] -= len(chunk)
        return chunk
    if not isinstance(node, Mapping):
        return ""

    kind = str(node.get("type") or "")
    if kind in _SKIPPED_ADF_TYPES:
        return ""
    attrs = node.get("attrs") if isinstance(node.get("attrs"), Mapping) else {}
    if kind == "text":
        return _adf_walk(node.get("text"), depth + 1, budget)
    if kind == "hardBreak":
        budget[0] -= 1
        return "\n"
    if kind == "mention":
        label = str(attrs.get("text") or "").strip()
        return _adf_walk(label, depth + 1, budget)
    if kind == "emoji":
        label = str(attrs.get("text") or attrs.get("shortName") or "").strip()
        return _adf_walk(label, depth + 1, budget)
    if kind in ("inlineCard", "blockCard", "embedCard"):
        return _adf_walk(_card_url(attrs), depth + 1, budget)
    if kind == "date":
        return _adf_walk(_format_adf_date(attrs.get("timestamp")), depth + 1, budget)
    if kind == "status":
        return _adf_walk(str(attrs.get("text") or "").strip(), depth + 1, budget)

    children = node.get("content")
    if not isinstance(children, list):
        raw_text = node.get("text")
        return _adf_walk(raw_text, depth + 1, budget) if isinstance(raw_text, str) else ""

    if kind == "orderedList":
        items: list[str] = []
        for idx, child in enumerate(children, start=1):
            if budget[0] <= 0:
                break
            item_text = _adf_walk(child, depth + 1, budget).strip()
            if item_text:
                items.append(f"{idx}. {item_text}")
        return "\n".join(items)
    if kind == "bulletList":
        items = []
        for child in children:
            if budget[0] <= 0:
                break
            item_text = _adf_walk(child, depth + 1, budget).strip()
            if item_text:
                items.append(f"- {item_text}")
        return "\n".join(items)
    if kind == "taskItem":
        marker = "[x] " if str(attrs.get("state") or "").upper() == "DONE" else "[ ] "
        inner = _adf_children_text(children, depth + 1, budget, sep="\n").strip()
        return f"{marker}{inner}".strip() if inner else ""
    if kind == "decisionItem":
        inner = _adf_children_text(children, depth + 1, budget, sep="\n").strip()
        return f"- {inner}" if inner else ""
    if kind == "tableRow":
        cells: list[str] = []
        for child in children:
            if budget[0] <= 0:
                break
            cell_text = _adf_walk(child, depth + 1, budget).replace("\n", " ").strip()
            cells.append(cell_text)
        return " | ".join(cells).strip(" |")
    if kind in ("paragraph", "heading"):
        return _adf_children_text(children, depth + 1, budget, sep="")
    if kind in _BLOCK_ADF_TYPES or kind in _INLINE_CONTAINER_ADF_TYPES:
        return _adf_children_text(children, depth + 1, budget, sep="\n")
    return _adf_children_text(children, depth + 1, budget, sep=" ")


def _adf_children_text(children: Sequence[Any], depth: int, budget: list[int], *, sep: str) -> str:
    parts: list[str] = []
    for child in children:
        if budget[0] <= 0:
            break
        piece = _adf_walk(child, depth, budget)
        if sep == "":
            if piece:
                parts.append(piece)
        else:
            stripped = piece.strip()
            if stripped:
                parts.append(stripped)
    return sep.join(parts)


def adf_to_text(node: Any, *, max_chars: int = _MAX_ADF_CHARS) -> str:
    """Flattens an Atlassian Document Format payload (or plain string) into plain text."""
    return _adf_walk(node, 0, [max_chars])


def _adf_node(kind: str, **fields: Any) -> dict[str, Any]:
    # Avoid dict-literal "type" keys, which test_wire_events scans as socket events.
    return {"type": kind, **fields}


def _text_to_adf(text: str) -> dict[str, Any]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    content = [
        _adf_node("paragraph", content=[_adf_node("text", text=line)] if line else [])
        for line in lines
    ]
    return _adf_node("doc", version=1, content=content or [_adf_node("paragraph", content=[])])


def _link_pr_adf(url: str) -> dict[str, Any]:
    return _adf_node(
        "doc",
        version=1,
        content=[
            _adf_node(
                "paragraph",
                content=[
                    _adf_node("text", text="Pull request: "),
                    _adf_node(
                        "text",
                        text=url,
                        marks=[_adf_node("link", attrs={"href": url})],
                    ),
                ],
            )
        ],
    )


def _scrub_secrets(text: str, secrets: Sequence[str]) -> str:
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "...")
    return cleaned


def _clean_text(
    value: Any,
    *,
    secrets: Sequence[str] = (),
    limit: int = 0,
    single_line: bool = False,
) -> str:
    raw = adf_to_text(value)
    if not raw:
        return ""
    stripped = tools_web.strip_invisible_unicode(_scrub_secrets(raw, secrets))
    if "<" in stripped or "&lt;" in stripped:
        decoded = stripped
        for _ in range(3):
            if "&" not in decoded:
                break
            next_decoded = html.unescape(decoded)
            if next_decoded == decoded:
                break
            decoded = next_decoded
        stripped = tools_web.html_to_text(decoded)
    stripped = _scrub_secrets(stripped, secrets)
    cleaned = clean_host_text(stripped, limit=0, single_line=single_line)
    cleaned = _scrub_secrets(cleaned, secrets)
    if limit > 0 and len(cleaned) > limit:
        return cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def _escape_jql(text: str) -> str:
    cleaned = tools_web.strip_invisible_unicode(text)
    cleaned = "".join(ch if ch.isprintable() and ch not in ("\n", "\r", "\t") else " " for ch in cleaned)
    cleaned = " ".join(cleaned.split())[:_MAX_QUERY_CHARS]
    return cleaned.replace("\\", "\\\\").replace('"', '\\"')


def _issue_state(status: Any) -> Literal["open", "closed"]:
    if not isinstance(status, Mapping):
        return "open"
    category = status.get("statusCategory")
    if isinstance(category, Mapping):
        cat_key = str(category.get("key") or "").strip().lower()
        if cat_key == "done":
            return "closed"
        if cat_key in ("new", "indeterminate"):
            return "open"
    name = str(status.get("name") or "").strip().lower()
    return "closed" if name in _DONE_NAMES else "open"


def _author(fields: Mapping[str, Any], *, secrets: Sequence[str] = ()) -> str:
    raw = fields.get("reporter") or fields.get("creator")
    if isinstance(raw, Mapping):
        return _clean_text(raw.get("displayName") or raw.get("name") or "", secrets=secrets, single_line=True)
    return _clean_text(raw or "", secrets=secrets, single_line=True)


def _pick_transition(transitions: Any, target: Literal["open", "closed"]) -> str | None:
    if not isinstance(transitions, list):
        return None
    candidates: list[tuple[int, str]] = []
    for entry in transitions:
        if not isinstance(entry, Mapping):
            continue
        tid = entry.get("id")
        if tid is None or not str(tid).strip():
            continue
        tid_str = str(tid).strip()
        trans_name = str(entry.get("name") or "").strip().lower()
        to_obj = entry.get("to") if isinstance(entry.get("to"), Mapping) else {}
        to_name = str(to_obj.get("name") or "").strip().lower()
        cat_obj = to_obj.get("statusCategory") if isinstance(to_obj.get("statusCategory"), Mapping) else {}
        cat_key = str(cat_obj.get("key") or "").strip().lower()
        if target == "closed":
            if cat_key == "done":
                rank = 0 if (to_name in _DONE_NAMES or trans_name in _DONE_NAMES) else 1
                candidates.append((rank, tid_str))
            elif not cat_key and (to_name in _DONE_NAMES or trans_name in _DONE_NAMES):
                candidates.append((2, tid_str))
        else:
            if cat_key == "done":
                continue
            if "reopen" in trans_name or "reopen" in to_name:
                candidates.append((0, tid_str))
            elif cat_key == "new":
                candidates.append((1, tid_str))
            elif cat_key == "indeterminate":
                candidates.append((2, tid_str))
            elif not cat_key and (to_name in _OPEN_NAMES or trans_name in _OPEN_NAMES):
                candidates.append((3, tid_str))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


def _extract_error_detail(raw: bytes, secrets: Sequence[str]) -> str:
    if not raw:
        return ""
    try:
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return _clean_text(raw.decode("utf-8", errors="replace"), secrets=secrets, limit=240, single_line=True)
    if not isinstance(parsed, Mapping):
        return ""
    parts: list[str] = []
    messages = parsed.get("errorMessages")
    if isinstance(messages, list):
        parts.extend(str(item) for item in messages if isinstance(item, str) and item.strip())
    errors = parsed.get("errors")
    if isinstance(errors, Mapping):
        parts.extend(f"{k}: {v}" for k, v in errors.items() if isinstance(k, str) and isinstance(v, str) and v.strip())
    return _clean_text("; ".join(parts), secrets=secrets, limit=240, single_line=True)


def _check_labels(labels: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in labels:
        label = check_label(raw)
        if any(ch.isspace() for ch in label):
            raise HostProblem(words.host_missing_field(_BAD_LABEL))
        refuse_host_secrets(label, what="issue", where="labels")
        if label not in cleaned:
            cleaned.append(label)
    return cleaned


class JiraHost(Host):
    priority = 50
    kind = "jira"
    cli = ""
    name = "Jira"
    login_command = ""
    supports_issues = True
    supports_pull_requests = False
    auth_kind = "token"

    def __init__(
        self,
        *,
        url: str | None = None,
        project: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: tools_web.Resolver | None = None,
        allow_loopback: bool = False,
    ) -> None:
        self._url = _check_base_url(url) if url else None
        self._project = _check_project_key(project) if project else None
        self._transport = transport
        self._resolver = resolver
        self._allow_loopback = allow_loopback

    def matches_remote(self, url: str) -> bool:
        return False

    def for_project(self, url: str | None, project: str | None) -> JiraHost:
        if not url and not project:
            return self
        return JiraHost(
            url=url,
            project=project,
            transport=self._transport,
            resolver=self._resolver,
            allow_loopback=self._allow_loopback,
        )

    def _require_base_url(self) -> str:
        if not self._url:
            raise HostProblem(_NEED_URL)
        return self._url

    def _browse_base(self) -> str:
        if not self._url:
            return ""
        # Atlassian's API gateway URL is not a browser-openable Jira site.
        if (urlsplit(self._url).hostname or "").lower() == "api.atlassian.com":
            return ""
        return self._url

    def _issue_key(self, number: int | str) -> str:
        if isinstance(number, bool):
            raise HostProblem(words.host_missing_field(_BAD_KEY))
        if isinstance(number, int):
            if number < 1 or not self._project:
                raise HostProblem(words.host_missing_field(_BAD_KEY))
            return f"{self._project}-{number}"
        cleaned = number.strip()
        if not _ISSUE_KEY_RE.fullmatch(cleaned):
            raise HostProblem(words.host_missing_field(_BAD_KEY))
        return cleaned.upper()

    def _is_atlassian_cloud(self) -> bool:
        if not self._url:
            return False
        host = (urlsplit(self._url).hostname or "").lower()
        return host.endswith(".atlassian.net")

    def _auth_header(self, account: str | None) -> tuple[str, tuple[str, ...]]:
        if self.kind in host_keys.keys.unavailable:
            raise HostAuthError(host_keys.LOCKED)
        base = self._require_base_url()
        try:
            token = host_keys.keys.token(self.kind, base, account)
        except ValueError:
            raise HostProblem(host_keys.INVALID) from None
        if not token:
            raise HostAuthError(_NOT_SIGNED_IN)
        cleaned_account = (account or "").strip()
        if cleaned_account and "@" in cleaned_account:
            if not _EMAIL_RE.fullmatch(cleaned_account):
                raise HostProblem(host_keys.INVALID)
            blob = base64.b64encode(f"{cleaned_account}:{token}".encode("utf-8")).decode("ascii")
            return f"Basic {blob}", (token, blob)
        if self._is_atlassian_cloud():
            raise HostProblem(_NEED_EMAIL)
        return f"Bearer {token}", (token,)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        action: str,
        account: str | None = None,
        json_body: Mapping[str, Any] | None = None,
        params: Mapping[str, str] | None = None,
        allow_not_found: bool = False,
    ) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
        base = self._require_base_url()
        auth_header, secrets = self._auth_header(account)
        url = f"{base}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        headers = {
            "Authorization": auth_header,
            "Accept": "application/json",
        }
        content: bytes | None = None
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            content = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        try:
            async with asyncio.timeout(_REQUEST_TIMEOUT):
                async with tools_web.safe_stream(
                    method,
                    url,
                    headers=headers,
                    content=content,
                    allow_loopback=self._allow_loopback,
                    require_https=True,
                    max_redirects=0,
                    timeout=_REQUEST_TIMEOUT,
                    transport=self._transport,
                    resolver=self._resolver,
                ) as (response, _):
                    status = response.status_code
                    raw, truncated = await tools_web.read_bounded_bytes(response, _MAX_RESPONSE_BYTES)
        except TimeoutError:
            raise HostProblem(words.host_action_failed(self.name, action, "request timed out")) from None
        except tools_web.UnsafeURLError as exc:
            if str(exc) == "Too many redirects.":
                raise HostProblem(_REDIRECTED) from None
            detail = _clean_text(str(exc), secrets=secrets, limit=240, single_line=True)
            raise HostProblem(words.host_action_failed(self.name, action, detail)) from None
        except tools_web.WebError as exc:
            detail = _clean_text(str(exc), secrets=secrets, limit=240, single_line=True)
            raise HostProblem(words.host_action_failed(self.name, action, detail)) from None
        except httpx.HTTPError as exc:
            detail = _clean_text(str(exc), secrets=secrets, limit=240, single_line=True)
            raise HostProblem(words.host_action_failed(self.name, action, detail)) from None

        if status in (401, 403):
            raise HostAuthError(_AUTH_REJECTED)
        if status == 404:
            if allow_not_found:
                return None, secrets
            detail = _extract_error_detail(raw, secrets)
            raise HostNotFound(words.host_action_failed(self.name, action, detail or "issue not found"))
        if status in (301, 302, 303, 307, 308):
            raise HostProblem(_REDIRECTED)
        if 300 <= status < 400:
            raise HostProblem(words.host_action_failed(self.name, action, f"HTTP {status}"))
        if status == 429:
            raise HostProblem(_RATE_LIMITED)
        if truncated:
            raise HostProblem(_TOO_LARGE)
        if status >= 400:
            detail = _extract_error_detail(raw, secrets)
            raise HostProblem(words.host_action_failed(self.name, action, detail or f"HTTP {status}"))
        if status == 204 or not raw:
            return {}, secrets
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HostProblem(_INVALID_REPLY) from None
        if not isinstance(parsed, dict):
            raise HostProblem(_INVALID_REPLY)
        return parsed, secrets

    def _read_issue(self, entry: Mapping[str, Any], *, secrets: Sequence[str] = ()) -> Issue | None:
        raw_key = str(entry.get("key") or "").strip()
        if not _ISSUE_KEY_RE.fullmatch(raw_key):
            return None
        key = raw_key.upper()
        fields = entry.get("fields") if isinstance(entry.get("fields"), Mapping) else {}
        labels = [
            clean
            for raw in fields.get("labels") or []
            if isinstance(raw, str) and (clean := _clean_text(raw, secrets=secrets, single_line=True))
        ]
        browse = self._browse_base()
        url = clean_url(f"{browse}/browse/{key}") if browse else ""
        if url and any(secret and secret in url for secret in secrets):
            url = ""
        updated = fields.get("updated")
        updated_at = (
            _clean_text(updated, secrets=secrets, single_line=True)
            if isinstance(updated, str) and updated.strip()
            else None
        )
        return Issue(
            number=key,
            tracker=self.kind,
            title=_clean_text(fields.get("summary") or "", secrets=secrets, single_line=True),
            state=_issue_state(fields.get("status")),
            labels=labels,
            url=url,
            body_excerpt=_clean_text(fields.get("description"), secrets=secrets, limit=BODY_EXCERPT_CHARS),
            author=_author(fields, secrets=secrets),
            updated_at=updated_at,
        )

    async def _fetch_issue(self, key: str, *, account: str | None, allow_not_found: bool = False) -> Issue | None:
        payload, secrets = await self._request_json(
            "GET",
            f"/rest/api/3/issue/{key}",
            action=f"read issue {key}",
            account=account,
            params={"fields": ",".join(_ISSUE_FIELDS)},
            allow_not_found=allow_not_found,
        )
        if payload is None:
            return None
        issue = self._read_issue(payload, secrets=secrets)
        if issue is None:
            raise HostProblem(_INVALID_REPLY)
        return issue

    async def status(self, folder: str, *, account: str | None = None) -> HostStatus:
        if self.kind in host_keys.keys.unavailable:
            return HostStatus(kind=None, cli=None, installed=True, signed_in=False)
        if self._url:
            try:
                signed_in = bool(host_keys.keys.token(self.kind, self._url, account))
            except ValueError:
                signed_in = False
            shown = account if (signed_in and account) else None
            return HostStatus(
                kind=None,
                cli=None,
                installed=True,
                signed_in=signed_in,
                account=shown,
                username=shown,
                accounts=[shown] if shown else [],
            )
        return HostStatus(kind=None, cli=None, installed=True, signed_in=host_keys.keys.has(self.kind))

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
        if safe_page > _MAX_SEARCH_PAGES:
            return IssuePage(tracker=self.kind, issues=[], page=safe_page, has_more=False)
        clauses: list[str] = []
        if self._project:
            clauses.append(f'project = "{self._project}"')
        if state == "open":
            clauses.append("statusCategory != Done")
        elif state == "closed":
            clauses.append("statusCategory = Done")
        if cleaned_query := query.strip():
            refuse_host_secrets(cleaned_query, what="issue", where="search")
            if escaped := _escape_jql(cleaned_query):
                clauses.append(f'text ~ "{escaped}"')
        if not clauses:
            clauses.append("created IS NOT EMPTY")
        jql = " AND ".join(clauses) + " ORDER BY updated DESC"

        token: str | None = None
        seen_tokens: set[str] = set()
        payload: dict[str, Any] = {}
        secrets: tuple[str, ...] = ()
        for current_page in range(1, safe_page + 1):
            body: dict[str, Any] = {
                "jql": jql,
                "maxResults": safe_size,
                "fields": list(_ISSUE_FIELDS),
            }
            if token:
                body["nextPageToken"] = token
            reply, secrets = await self._request_json(
                "POST",
                "/rest/api/3/search/jql",
                action="list issues",
                account=account,
                json_body=body,
            )
            assert reply is not None
            payload = reply
            raw_next = payload.get("nextPageToken")
            next_token = raw_next.strip() if isinstance(raw_next, str) and raw_next.strip() else None
            is_last = payload.get("isLast")
            if current_page < safe_page:
                if is_last is True or not next_token or next_token in seen_tokens:
                    return IssuePage(tracker=self.kind, issues=[], page=safe_page, has_more=False)
                seen_tokens.add(next_token)
                token = next_token

        raw_issues = payload.get("issues")
        if not isinstance(raw_issues, list):
            raise HostProblem(_INVALID_REPLY)
        items: list[Issue] = []
        for entry in raw_issues:
            if not isinstance(entry, Mapping):
                continue
            parsed = self._read_issue(entry, secrets=secrets)
            if parsed is not None:
                items.append(parsed)
        raw_next = payload.get("nextPageToken")
        next_token = raw_next.strip() if isinstance(raw_next, str) and raw_next.strip() else None
        is_last = payload.get("isLast")
        has_more = (
            safe_page < _MAX_SEARCH_PAGES
            and is_last is not True
            and next_token is not None
            and next_token not in seen_tokens
        )
        return IssuePage(tracker=self.kind, issues=items, page=safe_page, has_more=has_more)

    async def create_issue(
        self,
        folder: str,
        title: str,
        body: str = "",
        *,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue:
        if not self._project:
            raise HostProblem(_NEED_PROJECT)
        clean_title = check_non_empty(title, what="an issue title")
        refuse_host_secrets(clean_title, what="issue", where="title")
        refuse_host_secrets(body, what="issue", where="body")
        clean_labels = _check_labels(labels or [])
        fields: dict[str, Any] = {
            "project": {"key": self._project},
            "summary": clean_title,
            "issuetype": {"name": "Task"},
        }
        if body:
            fields["description"] = _text_to_adf(body)
        if clean_labels:
            fields["labels"] = clean_labels
        reply, secrets = await self._request_json(
            "POST",
            "/rest/api/3/issue",
            action="create the issue",
            account=account,
            json_body={"fields": fields},
        )
        assert reply is not None
        raw_key = str(reply.get("key") or "").strip()
        if not _ISSUE_KEY_RE.fullmatch(raw_key):
            raise HostProblem(_INVALID_REPLY)
        key = raw_key.upper()
        try:
            fetched = await self._fetch_issue(key, account=account, allow_not_found=True)
        except HostProblem:
            fetched = None
        if fetched is not None:
            return fetched
        browse = self._browse_base()
        return Issue(
            number=key,
            tracker=self.kind,
            title=_clean_text(clean_title, secrets=secrets, single_line=True),
            state="open",
            labels=clean_labels,
            url=clean_url(f"{browse}/browse/{key}") if browse else "",
            body_excerpt=_clean_text(body, secrets=secrets, limit=BODY_EXCERPT_CHARS),
        )

    async def update_issue(
        self,
        folder: str,
        number: int | str,
        *,
        state: Literal["open", "closed"] | None = None,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue:
        key = self._issue_key(number)
        if state is None and labels is None:
            raise HostProblem(words.host_missing_field("a state or label update"))
        clean_labels = _check_labels(labels) if labels is not None else None
        transition_id: str | None = None
        if state is not None:
            current = await self._fetch_issue(key, account=account)
            assert current is not None
            if current.state == state:
                if clean_labels is None:
                    return current
            else:
                reply, _ = await self._request_json(
                    "GET",
                    f"/rest/api/3/issue/{key}/transitions",
                    action=f"read transitions for issue {key}",
                    account=account,
                )
                assert reply is not None
                transition_id = _pick_transition(reply.get("transitions"), state)
                if transition_id is None:
                    raise HostProblem(_NO_TRANSITION)
        if clean_labels is not None:
            await self._request_json(
                "PUT",
                f"/rest/api/3/issue/{key}",
                action=f"update labels on issue {key}",
                account=account,
                json_body={"fields": {"labels": clean_labels}},
            )
        if transition_id is not None:
            await self._request_json(
                "POST",
                f"/rest/api/3/issue/{key}/transitions",
                action=f"update issue {key}",
                account=account,
                json_body={"transition": {"id": transition_id}},
            )
        updated = await self._fetch_issue(key, account=account)
        assert updated is not None
        return updated

    async def link_pr(self, folder: str, number: int | str, url: str, *, account: str | None = None) -> None:
        key = self._issue_key(number)
        raw_url = url.strip()
        cleaned = clean_url(raw_url)
        if not cleaned or cleaned != raw_url or not cleaned.startswith("https://") or ".." in urlsplit(cleaned).path.split("/"):
            raise HostProblem(words.host_missing_field("an HTTPS pull request address"))
        refuse_host_secrets(cleaned, what="issue", where="link")
        await self._request_json(
            "POST",
            f"/rest/api/3/issue/{key}/comment",
            action=f"link pull request to issue {key}",
            account=account,
            json_body={"body": _link_pr_adf(cleaned)},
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
        raise HostNotSupported(_NO_PULL_REQUESTS)

    async def check_logs(self, folder: str, detail: PullRequestDetail, *, account: str | None = None) -> str:
        raise HostNotSupported(_NO_PULL_REQUESTS)

    async def list_requests(
        self,
        folder: str,
        *,
        view: RequestView = "open",
        page: int = 1,
        page_size: int = PAGE_SIZE,
        account: str | None = None,
    ) -> PullRequestPage:
        raise HostNotSupported(_NO_PULL_REQUESTS)

    async def merge_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        squash: bool = False,
        account: str | None = None,
    ) -> None:
        raise HostNotSupported(_NO_PULL_REQUESTS)

    async def set_ready(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        raise HostNotSupported(_NO_PULL_REQUESTS)

    async def close_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        raise HostNotSupported(_NO_PULL_REQUESTS)

    async def reopen_request(
        self,
        folder: str,
        number: int,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        raise HostNotSupported(_NO_PULL_REQUESTS)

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
        raise HostNotSupported(_NO_PULL_REQUESTS)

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
        raise HostNotSupported(_NO_PULL_REQUESTS)

    async def set_reviewers(
        self,
        folder: str,
        number: int,
        reviewers: list[str],
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        raise HostNotSupported(_NO_PULL_REQUESTS)

    async def update_base(
        self,
        folder: str,
        number: int,
        base: str,
        *,
        head_sha: str | None = None,
        account: str | None = None,
    ) -> None:
        raise HostNotSupported(_NO_PULL_REQUESTS)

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
        raise HostNotSupported(_NO_PULL_REQUESTS)


ADAPTER = JiraHost()
