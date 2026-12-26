"""Linear issue tracker adapter over the official remote MCP server (`mcp.linear.app`)."""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Literal, TypeVar

import httpx

from .. import host_keys, words
from ..agents.keychain import KeychainError
from ..config import _write_private_file, get_config_path
from ..files.hiding import Values, without_secrets
from ..files.net import get_global_values, set_global_source
from ..git_run import GitProblem
from ..mcp_client import (
    HttpMcpClient,
    McpAuthError,
    McpCallResult,
    McpError,
    McpSsrfError,
    McpTool,
    Resolver,
)
from ..mcp_oauth import OAuthManager, OAuthSignInState, OAuthTokens, OpenUrl
from ..outcomes import load_project_values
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
    check_account,
    check_label,
    check_non_empty,
    clean_host_text,
    clean_url,
    is_auth_error,
    is_not_found_error,
    refuse_host_secrets,
    slice_page,
)

LINEAR_ID = "linear"
LINEAR_MCP_URL = "https://mcp.linear.app/mcp"
_MAX_FILTER_PAGES = 10
_MAX_UNESCAPE_PASSES = 16
_CLOSED_STATES = frozenset({"completed", "canceled", "cancelled", "duplicate", "closed", "done"})
_STATE_FOR_UPDATE = {"open": "Todo", "closed": "Done"}
_ISSUE_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,48}-[1-9][0-9]{0,17}$")
_URL_ISSUE_KEY_RE = re.compile(r"/issue/([A-Za-z][A-Za-z0-9_]{0,48}-[1-9][0-9]{0,17})(?:/|[?#]|$)")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_INT_ID_RE = re.compile(r"^[1-9][0-9]{0,17}$")
_TEAM_RE = re.compile(r"^[\w][\w.@/-]{0,199}$")
_PR_URL_RE = re.compile(
    r"^https://[A-Za-z0-9.-]+(?::[0-9]+)?/[\w./~-]+/(?:pull|pulls|merge_requests|pull-requests|_pullRequest)/[1-9][0-9]*$"
)
_INVISIBLE_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)
_SCRIPT_OR_STYLE_RE = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_SCRIPT_OR_STYLE_RE = re.compile(r"<(script|style)\b.*", re.IGNORECASE | re.DOTALL)

_NOT_SIGNED_IN = "Not signed in to Linear. Sign in from Settings, Trackers."  # words: draft
_NO_PULL_REQUESTS = "Linear tracks issues only. Pull requests use your Git host."  # words: draft
_INVALID_REPLY = "Couldn’t read the reply from Linear."  # words: draft
_TOOL_MISSING = "Linear didn’t offer that action on this connection."  # words: draft

T = TypeVar("T")


def _scrub_known(text: str, project_values: Values | None = None) -> str:
    """Redacts only known secrets so opaque JSON fields such as pagination cursors stay intact."""
    if not text:
        return text
    if project_values is not None:
        text = project_values.out_of(text)
    if values := get_global_values():
        text = values.out_of(text)
    return text


def _scrub_secret(text: str, project_values: Values | None = None) -> str:
    if not text:
        return text
    return without_secrets(_scrub_known(text, project_values))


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


def _clean_text(
    raw: Any,
    *,
    limit: int = 0,
    single_line: bool = False,
    project_values: Values | None = None,
) -> str:
    if raw is None:
        return ""
    text = _strip_markup(_INVISIBLE_RE.sub("", str(raw)))
    if project_values is not None:
        text = project_values.out_of(text)
    cleaned = clean_host_text(text, limit=0, single_line=single_line)
    # Re-apply project values after tag removal in case markup split a secret value.
    if project_values is not None:
        cleaned = project_values.out_of(cleaned)
    if limit > 0 and len(cleaned) > limit:
        return cleaned[: limit - 1].rstrip() + "…"
    return cleaned


def _clean_issue_url(raw: Any, project_values: Values | None = None) -> str:
    cleaned = clean_url(raw)
    if not cleaned:
        return ""
    if project_values is not None and project_values.out_of(cleaned) != cleaned:
        return ""
    return cleaned


async def _load_values(folder: str) -> Values | None:
    if not folder or not os.path.isdir(folder):
        return None
    try:
        return await load_project_values(folder)
    except (OSError, TimeoutError, GitProblem):
        raise HostProblem(words.HOST_SCRUB_FAILED) from None


def _check_linear_url(url: str | None) -> str:
    cleaned = (url or LINEAR_MCP_URL).strip().rstrip("/")
    if not cleaned:
        return LINEAR_MCP_URL
    try:
        host_keys.origin(cleaned)
    except ValueError:
        raise HostProblem(host_keys.INVALID) from None
    return cleaned


def _check_team(project: str | None) -> str | None:
    if project is None:
        return None
    cleaned = project.strip()
    if not cleaned:
        return None
    if not _TEAM_RE.fullmatch(cleaned) or ".." in cleaned or not host_keys.safe(cleaned):
        raise HostProblem(words.host_missing_field("a valid Linear team"))  # words: draft
    return cleaned


def _check_issue_id(number: int | str) -> int | str:
    if isinstance(number, bool):
        raise HostProblem(words.host_missing_field("a valid issue number"))
    text = str(number).strip()
    if _INT_ID_RE.fullmatch(text):
        return int(text)
    if _ISSUE_KEY_RE.fullmatch(text):
        return text
    raise HostProblem(words.host_missing_field("a valid issue number"))


def _check_pr_url(url: str) -> str:
    cleaned = url.strip()
    if (
        not _PR_URL_RE.fullmatch(cleaned)
        or clean_url(cleaned) != cleaned
        or ".." in cleaned.split("/")
    ):
        raise HostProblem(words.host_missing_field("an HTTPS pull request address"))  # words: draft
    refuse_host_secrets(cleaned, what="issue", where="link")
    return cleaned


def _remember_tokens(tokens: OAuthTokens) -> None:
    for secret in (tokens.access_token, tokens.refresh_token, tokens.client_secret):
        if secret:
            host_keys.VALUES.remember("TRACKER_TOKEN", secret)
    set_global_source("hosts_trackers", host_keys.VALUES)


def _marker_path():
    return get_config_path().with_suffix(f".{LINEAR_ID}.keychain")


def _read_state(raw: Any) -> Literal["open", "closed"]:
    if isinstance(raw, Mapping):
        kind = str(raw.get("type") or raw.get("name") or "").strip().lower()
    else:
        kind = str(raw or "").strip().lower()
    return "closed" if kind in _CLOSED_STATES else "open"


def _read_author(entry: Mapping[str, Any], *, project_values: Values | None = None) -> str:
    raw = entry.get("creator") or entry.get("createdBy") or entry.get("author")
    if isinstance(raw, Mapping):
        return _clean_text(
            raw.get("displayName") or raw.get("name") or raw.get("username") or "",
            single_line=True,
            project_values=project_values,
        )
    return _clean_text(raw, single_line=True, project_values=project_values)


def _read_labels(raw: Any, *, project_values: Values | None = None) -> list[str]:
    if isinstance(raw, Mapping) and isinstance(raw.get("nodes"), list):
        items = raw["nodes"]
    elif isinstance(raw, list):
        items = raw
    else:
        return []
    labels: list[str] = []
    for item in items:
        value = item.get("name") if isinstance(item, Mapping) else item
        cleaned = _clean_text(value, single_line=True, project_values=project_values)
        if cleaned:
            labels.append(cleaned)
    return labels


def _issue_number_from(entry: Mapping[str, Any]) -> int | str | None:
    identifier = entry.get("identifier")
    if isinstance(identifier, str) and _ISSUE_KEY_RE.fullmatch(identifier.strip()):
        return identifier.strip()
    raw_num = entry.get("number")
    if isinstance(raw_num, int) and not isinstance(raw_num, bool) and raw_num >= 1:
        return raw_num
    raw_id = entry.get("id")
    if isinstance(raw_id, str):
        candidate = raw_id.strip()
        if _ISSUE_KEY_RE.fullmatch(candidate):
            return candidate
        if _INT_ID_RE.fullmatch(candidate):
            return int(candidate)
    return None


def _extract_key_from_url(url: str) -> str | None:
    if not url:
        return None
    match = _URL_ISSUE_KEY_RE.search(url)
    return match.group(1) if match else None


def _raw_uuid_id(entry: Mapping[str, Any]) -> str | None:
    raw_id = entry.get("id")
    if isinstance(raw_id, str):
        candidate = raw_id.strip()
        if _UUID_RE.fullmatch(candidate):
            return candidate
    return None


def _read_issue(
    entry: Mapping[str, Any],
    *,
    project_values: Values | None = None,
    fallback_number: int | str | None = None,
) -> Issue:
    issue_url = _clean_issue_url(entry.get("url"), project_values)
    number = _issue_number_from(entry) or _extract_key_from_url(issue_url) or fallback_number
    if number is None:
        raise ValueError("Missing issue identifier")
    body = entry.get("description") if entry.get("description") is not None else entry.get("body")
    updated = entry.get("updatedAt") or entry.get("updated_at")
    return Issue(
        number=number,
        tracker=LINEAR_ID,
        title=_clean_text(entry.get("title"), single_line=True, project_values=project_values),
        state=_read_state(entry.get("state")),
        labels=_read_labels(entry.get("labels"), project_values=project_values),
        url=issue_url,
        body_excerpt=_clean_text(body, limit=BODY_EXCERPT_CHARS, project_values=project_values),
        author=_read_author(entry, project_values=project_values),
        updated_at=_clean_text(updated, single_line=True, project_values=project_values) or None,
    )


def _parse_tool_payload(
    result: McpCallResult,
    *,
    action: str,
    expect_json: bool = True,
    project_values: Values | None = None,
) -> Any:
    if result.is_error:
        cleaned = _clean_text(result.output, project_values=project_values)
        if is_auth_error(result.output):
            raise HostAuthError(_NOT_SIGNED_IN)
        if is_not_found_error(result.output):
            raise HostNotFound(words.host_action_failed("Linear", action, cleaned))
        raise HostProblem(words.host_action_failed("Linear", action, cleaned))
    if not expect_json:
        return result.output
    if result.truncated:
        raise HostProblem(_INVALID_REPLY)
    text = result.output.strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except ValueError as exc:
        raise HostProblem(_INVALID_REPLY) from exc


def _extract_issues_page(parsed: Any) -> tuple[list[Any], bool, str | None]:
    if isinstance(parsed, list):
        return parsed, False, None
    if not isinstance(parsed, Mapping):
        raise HostProblem(_INVALID_REPLY)
    items: list[Any] | None = None
    for key in ("issues", "nodes", "items"):
        value = parsed.get(key)
        if isinstance(value, list):
            items = value
            break
    if items is None:
        raise HostProblem(_INVALID_REPLY)
    page_info = parsed.get("pageInfo") if isinstance(parsed.get("pageInfo"), Mapping) else {}
    raw_cursor = page_info.get("endCursor") or parsed.get("nextCursor") or parsed.get("endCursor")
    cursor = raw_cursor.strip() if isinstance(raw_cursor, str) and raw_cursor.strip() else None
    if page_info.get("hasNextPage") is False:
        return items, False, None
    has_more = bool(page_info.get("hasNextPage")) or cursor is not None
    return items, has_more, cursor


def _extract_issue_dict(parsed: Any) -> dict[str, Any]:
    if not isinstance(parsed, Mapping):
        raise HostProblem(_INVALID_REPLY)
    nested = parsed.get("issue")
    if isinstance(nested, Mapping):
        return dict(nested)
    return dict(parsed)


def _pick_tool(tools: Mapping[str, McpTool], *names: str) -> McpTool:
    for name in names:
        if name in tools:
            return tools[name]
    raise HostNotSupported(_TOOL_MISSING)


def _cursor_param(tool: McpTool) -> str:
    props = tool.input_schema.get("properties") if isinstance(tool.input_schema, Mapping) else None
    if isinstance(props, Mapping) and "after" in props and "cursor" not in props:
        return "after"
    return "cursor"


class LinearOAuthStore:
    """Stores Linear OAuth tokens in the `hosts` Keychain item, bound to origin and account."""

    def __init__(self, url: str, account: str | None = None) -> None:
        self._origin = host_keys.origin(url)
        self._account = account or ""

    def load(self, server_id: str) -> OAuthTokens | None:
        del server_id
        try:
            raw = host_keys.STORE.get(LINEAR_ID)
        except KeychainError:
            host_keys.keys.unavailable.add(LINEAR_ID)
            raise McpError(host_keys.LOCKED) from None
        if not raw:
            return None
        try:
            entry = json.loads(raw)
            if not isinstance(entry, dict):
                return None
            if entry.get("origin") != self._origin or entry.get("account") != self._account:
                return None
            oauth = entry.get("oauth")
            if not isinstance(oauth, dict):
                return None
            tokens = OAuthTokens.from_dict(oauth)
        except (OSError, ValueError, TypeError):
            return None
        _remember_tokens(tokens)
        return tokens

    def save(self, server_id: str, tokens: OAuthTokens) -> None:
        del server_id
        entry = {
            "origin": self._origin,
            "account": self._account,
            "token": tokens.access_token,
            "oauth": tokens.to_dict(),
        }
        # Register tokens before writing so any Keychain error message is scrubbed.
        _remember_tokens(tokens)
        try:
            # Write marker before Keychain so host_keys.load() and changed() never miss a saved item.
            _write_private_file(_marker_path(), LINEAR_ID)
            host_keys.STORE.set(LINEAR_ID, json.dumps(entry))
        except (KeychainError, OSError):
            raise McpError(host_keys.LOCKED) from None
        host_keys.keys._saved[LINEAR_ID] = entry
        host_keys.keys.unavailable.discard(LINEAR_ID)

    def delete(self, server_id: str) -> None:
        del server_id
        try:
            raw = host_keys.STORE.get(LINEAR_ID)
            if raw:
                try:
                    entry = json.loads(raw)
                except (ValueError, TypeError):
                    entry = None
                if (
                    isinstance(entry, dict)
                    and isinstance(entry.get("origin"), str)
                    and isinstance(entry.get("account"), str)
                    and (entry.get("origin") != self._origin or entry.get("account") != self._account)
                ):
                    return
            host_keys.STORE.delete(LINEAR_ID)
        except (KeychainError, OSError):
            raise McpError(host_keys.LOCKED) from None
        host_keys.keys._saved.pop(LINEAR_ID, None)
        host_keys.keys.unavailable.discard(LINEAR_ID)
        try:
            _marker_path().unlink(missing_ok=True)
        except OSError:
            pass


class LinearHost(Host):
    priority = 40
    kind: Any = LINEAR_ID
    cli = ""
    name = "Linear"
    login_command = ""
    supports_issues = True
    supports_pull_requests = False
    auth_kind = "oauth"

    def __init__(
        self,
        *,
        url: str = LINEAR_MCP_URL,
        project: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        oauth_transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        open_url: OpenUrl | None = None,
        allow_loopback: bool = False,
    ) -> None:
        self._url = _check_linear_url(url)
        self._project = _check_team(project)
        self._transport = transport
        self._oauth_transport = oauth_transport
        self._resolver = resolver
        self._open_url = open_url
        self._allow_loopback = allow_loopback
        self._managers: dict[str, OAuthManager] = {}

    def matches_remote(self, url: str) -> bool:
        del url
        return False

    def for_project(self, url: str | None, project: str | None) -> LinearHost:
        checked_url = _check_linear_url(url) if url else self._url
        checked_project = _check_team(project)
        if checked_url == self._url and checked_project == self._project:
            return self
        return LinearHost(
            url=checked_url,
            project=checked_project,
            transport=self._transport,
            oauth_transport=self._oauth_transport,
            resolver=self._resolver,
            open_url=self._open_url,
            allow_loopback=self._allow_loopback,
        )

    def _store(self, account: str | None) -> LinearOAuthStore:
        return LinearOAuthStore(self._url, account)

    def _make_manager(self, account: str | None) -> OAuthManager:
        return OAuthManager(
            self._store(account),
            open_url=self._open_url,
            resolver=self._resolver,
            transport=self._oauth_transport,
            scrubber=_scrub_secret,
        )

    async def sign_in(
        self,
        *,
        account: str | None = None,
        scope: str | None = None,
        www_authenticate: str | None = None,
    ) -> OAuthSignInState:
        checked = check_account(account)
        key = checked or ""
        manager = self._make_manager(checked)
        previous = self._managers.pop(key, None)
        self._managers[key] = manager
        try:
            if previous is not None:
                await previous.close()
            return await manager.start(
                LINEAR_ID,
                self._url,
                scope=scope,
                www_authenticate=www_authenticate,
                allow_loopback=self._allow_loopback,
            )
        except BaseException as exc:
            if self._managers.get(key) is manager:
                self._managers.pop(key, None)
            await manager.close()
            if isinstance(exc, McpError):
                raise HostProblem(_scrub_secret(str(exc))) from exc
            raise

    def sign_in_state(self) -> OAuthSignInState | None:
        manager = self._managers.get("")
        return manager.state_of(LINEAR_ID) if manager else None

    async def finish_sign_in(self, *, account: str | None = None) -> OAuthTokens | None:
        checked = check_account(account)
        key = checked or ""
        manager = self._managers.get(key)
        if manager is None:
            try:
                return await asyncio.to_thread(self._store(checked).load, LINEAR_ID)
            except McpError as exc:
                raise HostProblem(_scrub_secret(str(exc))) from exc
        try:
            return await manager.wait(LINEAR_ID)
        except McpError as exc:
            raise HostProblem(_scrub_secret(str(exc))) from exc
        finally:
            if self._managers.get(key) is manager:
                self._managers.pop(key, None)
            await manager.close()

    async def cancel_sign_in(self, *, account: str | None = None) -> None:
        checked = check_account(account)
        manager = self._managers.pop(checked or "", None)
        if manager is not None:
            await manager.cancel(LINEAR_ID)
            await manager.close()

    async def sign_out(self, *, account: str | None = None) -> None:
        checked = check_account(account)
        existing = self._managers.pop(checked or "", None)
        manager = existing if existing is not None else self._make_manager(checked)
        try:
            await manager.delete_server(LINEAR_ID)
        except McpError as exc:
            raise HostProblem(_scrub_secret(str(exc))) from exc
        finally:
            await manager.close()

    async def status(self, folder: str, *, account: str | None = None) -> HostStatus:
        del folder
        checked = check_account(account)
        try:
            tokens = await asyncio.to_thread(self._store(checked).load, LINEAR_ID)
        except McpError as exc:
            raise HostProblem(_scrub_secret(str(exc))) from exc
        signed_in = tokens is not None
        shown = checked if signed_in else None
        return HostStatus(
            kind=None,
            cli=None,
            installed=True,
            signed_in=signed_in,
            account=shown,
            username=shown,
            accounts=[checked] if (signed_in and checked) else [],
        )

    async def _require_token(self, manager: OAuthManager) -> str:
        try:
            token = await manager.get_access_token(LINEAR_ID, allow_loopback=self._allow_loopback)
        except McpAuthError as exc:
            raise HostAuthError(_NOT_SIGNED_IN) from exc
        except McpError as exc:
            raise HostProblem(_scrub_secret(str(exc))) from exc
        if not token:
            raise HostAuthError(_NOT_SIGNED_IN)
        return token

    async def _with_client(
        self,
        folder: str,
        account: str | None,
        call: Callable[[HttpMcpClient, Mapping[str, McpTool], Values | None], Awaitable[T]],
        *,
        action: str,
    ) -> T:
        checked = check_account(account)
        # Use a short-lived manager so concurrent sign-in cancellation cannot close its client mid-call.
        manager = self._make_manager(checked)
        client: HttpMcpClient | None = None
        project_values: Values | None = None
        try:
            await self._require_token(manager)
            project_values = await _load_values(folder)

            async def auth_provider() -> str | None:
                token = await manager.get_access_token(LINEAR_ID, allow_loopback=self._allow_loopback)
                return f"Bearer {token}" if token else None

            async def on_unauthorized(www_authenticate: str | None) -> bool:
                del www_authenticate
                return await manager.refresh_after_unauthorized(
                    LINEAR_ID, allow_loopback=self._allow_loopback
                )

            client = HttpMcpClient(
                self._url,
                auth_header_provider=auth_provider,
                on_unauthorized=on_unauthorized,
                allow_loopback=self._allow_loopback,
                resolver=self._resolver,
                transport=self._transport,
                scrubber=lambda text: _scrub_known(text, project_values),
            )
            tool_list = await client.list_tools()
            tools = {tool.name: tool for tool in tool_list.tools}
            return await call(client, tools, project_values)
        except McpAuthError as exc:
            raise HostAuthError(_NOT_SIGNED_IN) from exc
        except McpSsrfError as exc:
            raise HostProblem(_scrub_secret(str(exc), project_values)) from exc
        except McpError as exc:
            raise HostProblem(
                words.host_action_failed(self.name, action, _scrub_secret(str(exc), project_values))
            ) from exc
        finally:
            if client is not None:
                await client.close()
            await manager.close()

    async def _fetch_issue(
        self,
        client: HttpMcpClient,
        tools: Mapping[str, McpTool],
        issue_id: int | str,
        *,
        project_values: Values | None = None,
    ) -> Issue | None:
        getter = tools.get("get_issue")
        if getter is None:
            return None
        result = await client.call_tool(getter.name, {"id": str(issue_id)})
        parsed = _parse_tool_payload(
            result, action=f"read issue {issue_id}", project_values=project_values
        )
        try:
            return _read_issue(
                _extract_issue_dict(parsed),
                project_values=project_values,
                fallback_number=issue_id,
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HostProblem(_INVALID_REPLY) from None

    async def _try_fetch_issue(
        self,
        client: HttpMcpClient,
        tools: Mapping[str, McpTool],
        issue_id: int | str,
        *,
        project_values: Values | None = None,
    ) -> Issue | None:
        try:
            return await self._fetch_issue(client, tools, issue_id, project_values=project_values)
        except HostAuthError:
            raise
        except HostProblem:
            return None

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
        safe_page = max(1, page)
        safe_size = max(1, min(PAGE_SIZE, page_size))
        needed = safe_page * safe_size + 1

        async def run(
            client: HttpMcpClient,
            tools: Mapping[str, McpTool],
            project_values: Values | None,
        ) -> IssuePage:
            tool = _pick_tool(tools, "list_issues")
            cursor_key = _cursor_param(tool)
            matched: list[Issue] = []
            seen_cursors: set[str] = set()
            cursor: str | None = None
            host_page = 0
            while host_page < _MAX_FILTER_PAGES and len(matched) < needed:
                host_page += 1
                args: dict[str, Any] = {"limit": safe_size}
                if self._project:
                    args["team"] = self._project
                if cleaned_query:
                    args["query"] = cleaned_query
                if cursor is not None:
                    args[cursor_key] = cursor
                result = await client.call_tool(tool.name, args)
                parsed = _parse_tool_payload(
                    result, action="list issues", project_values=project_values
                )
                raw_items, server_has_more, next_cursor = _extract_issues_page(parsed)
                for entry in raw_items:
                    if not isinstance(entry, Mapping):
                        continue
                    try:
                        issue = _read_issue(entry, project_values=project_values)
                    except (KeyError, TypeError, ValueError, AttributeError):
                        continue
                    if state != "all" and issue.state != state:
                        continue
                    matched.append(issue)
                if not server_has_more or not next_cursor or next_cursor in seen_cursors:
                    break
                seen_cursors.add(next_cursor)
                cursor = next_cursor
            # Report has_more only when another fetched match exists so callers never loop on empty pages.
            page_items, has_more = slice_page(matched, safe_page, safe_size, offset_applied=False)
            return IssuePage(
                tracker=LINEAR_ID,
                issues=page_items,
                page=safe_page,
                has_more=has_more,
                host=None,
            )

        return await self._with_client(folder, account, run, action="list issues")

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
        clean_labels = list(dict.fromkeys(check_label(lbl) for lbl in (labels or [])))
        refuse_host_secrets(clean_title, what="issue", where="title")
        refuse_host_secrets(body, what="issue", where="body")
        for label in clean_labels:
            refuse_host_secrets(label, what="issue", where="labels")
        if not self._project:
            raise HostProblem(words.host_missing_field("a Linear team"))  # words: draft

        async def run(
            client: HttpMcpClient,
            tools: Mapping[str, McpTool],
            project_values: Values | None,
        ) -> Issue:
            tool = _pick_tool(tools, "save_issue", "create_issue")
            args: dict[str, Any] = {"team": self._project, "title": clean_title}
            if body:
                args["description"] = body
            if clean_labels:
                args["labels"] = clean_labels
            result = await client.call_tool(tool.name, args)
            parsed = _parse_tool_payload(
                result, action="create the issue", project_values=project_values
            )
            raw_issue = _extract_issue_dict(parsed)
            issue_url = _clean_issue_url(raw_issue.get("url"), project_values)
            issue_id = _issue_number_from(raw_issue) or _extract_key_from_url(issue_url)
            uuid_id = _raw_uuid_id(raw_issue)
            if issue_id is not None and raw_issue.get("title"):
                try:
                    return _read_issue(
                        raw_issue, project_values=project_values, fallback_number=issue_id
                    )
                except (KeyError, TypeError, ValueError, AttributeError):
                    pass
            if issue_id is None and uuid_id is not None:
                fetched = await self._try_fetch_issue(
                    client, tools, uuid_id, project_values=project_values
                )
                if fetched is not None:
                    return fetched
                issue_id = uuid_id
            elif issue_id is not None:
                fetched = await self._try_fetch_issue(
                    client, tools, issue_id, project_values=project_values
                )
                if fetched is not None:
                    return fetched
            if issue_id is None:
                raise HostProblem(_INVALID_REPLY)
            return Issue(
                number=issue_id,
                tracker=LINEAR_ID,
                title=_clean_text(
                    raw_issue.get("title") or clean_title,
                    single_line=True,
                    project_values=project_values,
                ),
                state=_read_state(raw_issue["state"]) if raw_issue.get("state") is not None else "open",
                labels=(
                    _read_labels(raw_issue["labels"], project_values=project_values)
                    if raw_issue.get("labels") is not None
                    else [
                        _clean_text(lbl, single_line=True, project_values=project_values)
                        for lbl in clean_labels
                    ]
                ),
                url=issue_url,
                body_excerpt=_clean_text(
                    raw_issue.get("description")
                    if raw_issue.get("description") is not None
                    else (raw_issue.get("body") if raw_issue.get("body") is not None else body),
                    limit=BODY_EXCERPT_CHARS,
                    project_values=project_values,
                ),
                author=_read_author(raw_issue, project_values=project_values),
                updated_at=(
                    _clean_text(
                        raw_issue.get("updatedAt") or raw_issue.get("updated_at"),
                        single_line=True,
                        project_values=project_values,
                    )
                    or None
                ),
            )

        return await self._with_client(folder, account, run, action="create the issue")

    async def update_issue(
        self,
        folder: str,
        number: int | str,
        *,
        state: Literal["open", "closed"] | None = None,
        labels: list[str] | None = None,
        account: str | None = None,
    ) -> Issue:
        issue_id = _check_issue_id(number)
        if state is None and labels is None:
            raise HostProblem(words.host_missing_field("a state or label update"))
        clean_labels = (
            list(dict.fromkeys(check_label(lbl) for lbl in labels)) if labels is not None else None
        )
        if clean_labels:
            for label in clean_labels:
                refuse_host_secrets(label, what="issue", where="labels")

        async def run(
            client: HttpMcpClient,
            tools: Mapping[str, McpTool],
            project_values: Values | None,
        ) -> Issue:
            tool = _pick_tool(tools, "save_issue", "update_issue")
            args: dict[str, Any] = {"id": str(issue_id)}
            if state is not None:
                args["state"] = _STATE_FOR_UPDATE[state]
            if clean_labels is not None:
                args["labels"] = clean_labels
            result = await client.call_tool(tool.name, args)
            raw_text = _parse_tool_payload(
                result,
                action=f"update issue {issue_id}",
                expect_json=False,
                project_values=project_values,
            )
            raw_issue: dict[str, Any] = {}
            if not result.truncated and isinstance(raw_text, str) and raw_text.strip():
                try:
                    parsed = json.loads(raw_text)
                except ValueError:
                    parsed = None
                if isinstance(parsed, Mapping):
                    raw_issue = _extract_issue_dict(parsed)
            if raw_issue.get("title"):
                try:
                    return _read_issue(
                        raw_issue, project_values=project_values, fallback_number=issue_id
                    )
                except (KeyError, TypeError, ValueError, AttributeError):
                    pass
            fetched = await self._try_fetch_issue(
                client, tools, issue_id, project_values=project_values
            )
            if fetched is not None:
                return fetched
            return Issue(
                number=issue_id,
                tracker=LINEAR_ID,
                title=_clean_text(
                    raw_issue.get("title"), single_line=True, project_values=project_values
                ),
                state=(
                    _read_state(raw_issue["state"])
                    if raw_issue.get("state") is not None
                    else (state or "open")
                ),
                labels=(
                    _read_labels(raw_issue["labels"], project_values=project_values)
                    if raw_issue.get("labels") is not None
                    else [
                        _clean_text(lbl, single_line=True, project_values=project_values)
                        for lbl in (clean_labels or [])
                    ]
                ),
                url=_clean_issue_url(raw_issue.get("url"), project_values),
                body_excerpt=_clean_text(
                    raw_issue.get("description")
                    if raw_issue.get("description") is not None
                    else raw_issue.get("body"),
                    limit=BODY_EXCERPT_CHARS,
                    project_values=project_values,
                ),
                author=_read_author(raw_issue, project_values=project_values),
                updated_at=(
                    _clean_text(
                        raw_issue.get("updatedAt") or raw_issue.get("updated_at"),
                        single_line=True,
                        project_values=project_values,
                    )
                    or None
                ),
            )

        return await self._with_client(folder, account, run, action=f"update issue {issue_id}")

    async def link_pr(
        self,
        folder: str,
        number: int | str,
        url: str,
        *,
        account: str | None = None,
    ) -> None:
        issue_id = _check_issue_id(number)
        cleaned_url = _check_pr_url(url)

        async def run(
            client: HttpMcpClient,
            tools: Mapping[str, McpTool],
            project_values: Values | None,
        ) -> None:
            tool = _pick_tool(tools, "save_comment", "create_comment")
            result = await client.call_tool(
                tool.name,
                {"issueId": str(issue_id), "body": f"Pull request: {cleaned_url}"},
            )
            _parse_tool_payload(
                result,
                action="link the pull request",
                expect_json=False,
                project_values=project_values,
            )

        await self._with_client(folder, account, run, action="link the pull request")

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

    async def check_logs(
        self, folder: str, detail: PullRequestDetail, *, account: str | None = None
    ) -> str:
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


ADAPTER = LinearHost()
