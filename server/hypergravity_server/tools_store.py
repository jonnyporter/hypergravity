"""Persistent non-secret registry for web access, MCP servers, and skills."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import socket
import ipaddress
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from . import words
from .config import _write_private_file, get_config_path, get_db_path
from .files.env import is_risky
from .files.hiding import without_secrets
from .mcp_client import (
    DEFAULT_CALL_TIMEOUT_SECONDS,
    MAX_CALL_TIMEOUT_SECONDS,
    MAX_TOOLS,
    MIN_CALL_TIMEOUT_SECONDS,
    HttpMcpClient,
    McpAuthError,
    McpError,
    McpSsrfError,
    McpTool,
    StdioMcpClient,
    sanitize_error,
    validate_outbound_url as validate_mcp_url,
)
from .mcp_oauth import OAuthManager, OAuthTokens, OpenUrl
from .mcp_secrets import McpSecrets, RedactingFilter, SecretStoreError, default_secrets_dir
from .skills import SkillDetail, SkillSummary, discover_skills, get_skill_detail
from .tools_web import (
    UnsafeURLError,
    origin_of as web_origin_of,
    same_origin as web_same_origin,
    validate_outbound_url as validate_web_url,
)

logger = logging.getLogger(__name__)

CONFIG_VERSION = 1
MAC_ONLY_DETAIL = words.MAC_ONLY
_MAX_NAME_LEN = 120
_MAX_ARG_LEN = 4096
_MAX_ARGS = 128
_MAX_ENV_KEYS = 64
_MAX_PROJECTS = 50
_MAX_DOMAINS = 200
_MAX_DOMAIN_LEN = 255
_MAX_HEADER_LEN = 128
_MAX_SECRET_LEN = 16384
_MAX_CLIENT_ID_LEN = 256
_MAX_TOOL_POLICIES = 128

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,199}$", re.ASCII)
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,128}$", re.ASCII)
_BLOCKED_HEADERS = frozenset({
    "host", "content-length", "transfer-encoding", "connection",
    "keep-alive", "upgrade", "te", "trailer",
})
_STATE_LABELS = {
    "ready": "Ready",  # words: draft
    "connecting": "Connecting",  # words: draft
    "signing_in": "Waiting for sign-in",  # words: draft
    "sign_in_needed": "Sign-in needed",  # words: draft
    "off": "Off",  # words: draft
    "stopped": "Stopped",  # words: draft
    "failed": "Failed",  # words: draft
    "too_many_tools": "Too many tools",  # words: draft
}
_AGENT_SUPPORT = {"local": True, "claude": True, "codex": True, "antigravity": True}
_MCP_LOGGER_NAMES = (
    "hypergravity_server.mcp_client",
    "hypergravity_server.mcp_oauth",
    "hypergravity_server.tools_store",
    "hypergravity_server.tools_api",
)

WebProvider = Literal["duckduckgo", "custom"]
Transport = Literal["http", "stdio"]
AuthKind = Literal["none", "oauth", "header", "env"]
Scope = Literal["global", "project"]
ToolMode = Literal["ask", "allow", "blocked"]
IpResolver = Callable[[str, int], Awaitable[list[str]]]


class ToolsError(ValueError):
    """Plain API error carrying an HTTP status code."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class WebConfig(BaseModel):
    enabled: bool = True
    provider: WebProvider = "duckduckgo"
    custom_url: str | None = None
    allowed_domains: list[str] = Field(default_factory=list)
    blocked_domains: list[str] = Field(default_factory=list)


class ToolAnnotations(BaseModel):
    read_only_hint: bool = False


class ToolRecord(BaseModel):
    name: str
    description: str = ""
    schema_hash: str = ""
    mode: ToolMode = "ask"
    allowed_schema_hash: str | None = None
    schema_changed: bool = False
    enabled: bool = True
    annotations: ToolAnnotations = Field(default_factory=ToolAnnotations)


class ServerRecord(BaseModel):
    id: str
    name: str
    transport: Transport
    enabled: bool = True
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env_keys: list[str] = Field(default_factory=list)
    header_name: str | None = None
    auth_kind: AuthKind = "none"
    client_id: str | None = None
    scope: Scope = "global"
    projects: list[str] = Field(default_factory=list)
    timeout_seconds: int = int(DEFAULT_CALL_TIMEOUT_SECONDS)
    tools: list[ToolRecord] = Field(default_factory=list)
    listed_tool_count: int = 0
    too_many_tools: bool = False


class SkillOverride(BaseModel):
    enabled: bool | None = None
    is_hidden: bool | None = None
    scope: Scope | None = None
    projects: list[str] | None = None


class ToolsConfig(BaseModel):
    version: int = CONFIG_VERSION
    web: WebConfig = Field(default_factory=WebConfig)
    servers: list[ServerRecord] = Field(default_factory=list)
    skills: dict[str, SkillOverride] = Field(default_factory=dict)
    skill_folders: list[str] = Field(default_factory=list)


class _RuntimeState:
    def __init__(self, state: str = "off", last_error: str | None = None) -> None:
        self.state = state
        self.last_error = last_error


class _SecretsOAuthStore:
    def __init__(self, secrets_store: McpSecrets) -> None:
        self._secrets = secrets_store

    def load(self, server_id: str) -> OAuthTokens | None:
        raw = self._secrets.get_server_oauth(server_id)
        if not raw:
            return None
        try:
            return OAuthTokens.from_dict(raw)
        except ValueError:
            return None

    def save(self, server_id: str, tokens: OAuthTokens) -> None:
        self._secrets.set_server_oauth(server_id, tokens.to_dict())

    def delete(self, server_id: str) -> None:
        self._secrets.set_server_oauth(server_id, {})


def default_tools_path() -> Path:
    if os.environ.get("HYPERGRAVITY_CONFIG"):
        return get_config_path().parent / "tools.json"
    return get_db_path().parent / "tools.json"


def _has_control(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _clean_name(raw: str) -> str:
    name = raw.strip()
    if not name or len(name) > _MAX_NAME_LEN or _has_control(name):
        raise ToolsError("Enter an MCP server name, up to 120 characters.")  # words: draft
    return name


def _clean_command(raw: str | None) -> str:
    command = (raw or "").strip()
    if not command or len(command) > _MAX_ARG_LEN or "\0" in command or "\n" in command or "\r" in command:
        raise ToolsError("Enter a valid command for this MCP server.")  # words: draft
    return command


def _clean_args(raw: Sequence[str] | None) -> list[str]:
    items = list(raw or ())
    if len(items) > _MAX_ARGS:
        raise ToolsError(f"At most {_MAX_ARGS} arguments are allowed.")  # words: draft
    cleaned: list[str] = []
    for item in items:
        if not isinstance(item, str) or len(item) > _MAX_ARG_LEN or "\0" in item:
            raise ToolsError("Each command argument can be up to 4,096 characters and can’t contain null characters.")  # words: draft
        cleaned.append(item)
    return cleaned


def _clean_env_name(raw: str) -> str:
    name = raw.strip()
    if not _ENV_NAME_RE.fullmatch(name):
        raise ToolsError("Enter a valid environment key.")  # words: draft
    if is_risky(name):
        raise ToolsError(f"Environment key {name} isn’t allowed.")  # words: draft
    return name


def _clean_env_keys(raw: Sequence[str] | None) -> list[str]:
    items = list(raw or ())
    if len(items) > _MAX_ENV_KEYS:
        raise ToolsError(f"At most {_MAX_ENV_KEYS} environment keys are allowed.")  # words: draft
    return list(dict.fromkeys(_clean_env_name(item) for item in items))


def _clean_header_name(raw: str | None) -> str | None:
    if raw is None:
        return None
    name = raw.strip()
    if not name:
        return None
    if not _HEADER_NAME_RE.fullmatch(name) or name.lower() in _BLOCKED_HEADERS:
        raise ToolsError("That header name isn’t allowed.")  # words: draft
    return name


def _clean_secret_value(raw: str | None, label: str) -> str:
    if not isinstance(raw, str) or not raw or len(raw) > _MAX_SECRET_LEN:
        raise ToolsError(f"{label} is empty or too long.")  # words: draft
    if "\r" in raw or "\n" in raw or "\0" in raw:
        raise ToolsError(f"{label} can’t contain line breaks or null characters.")  # words: draft
    return raw


def _clean_client_id(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > _MAX_CLIENT_ID_LEN or _has_control(cleaned):
        raise ToolsError("Enter a valid client ID.")  # words: draft
    return cleaned


def _clean_timeout(raw: int | None) -> int:
    if raw is None:
        return int(DEFAULT_CALL_TIMEOUT_SECONDS)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ToolsError("Timeout must be a whole number of seconds.")  # words: draft
    low, high = int(MIN_CALL_TIMEOUT_SECONDS), int(MAX_CALL_TIMEOUT_SECONDS)
    if not (low <= raw <= high):
        raise ToolsError(f"Timeout must be between {low} and {high} seconds.")  # words: draft
    return raw


def _clean_projects(raw: Sequence[str] | None) -> list[str]:
    items = list(raw or ())
    if len(items) > _MAX_PROJECTS:
        raise ToolsError(f"At most {_MAX_PROJECTS} projects are allowed.")  # words: draft
    cleaned: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item.strip() or "\0" in item:
            raise ToolsError("Project paths must be valid absolute paths.")  # words: draft
        expanded = Path(item.strip()).expanduser()
        if not expanded.is_absolute():
            raise ToolsError("Project paths must be absolute.")  # words: draft
        cleaned.append(os.path.realpath(str(expanded)))
    return list(dict.fromkeys(cleaned))


def _clean_domains(raw: Sequence[str] | None) -> list[str]:
    items = list(raw or ())
    if len(items) > _MAX_DOMAINS:
        raise ToolsError(f"At most {_MAX_DOMAINS} domains are allowed.")  # words: draft
    cleaned: list[str] = []
    for item in items:
        if not isinstance(item, str) or _has_control(item):
            raise ToolsError("Enter valid domain names.")  # words: draft
        rule = item.strip().lower()
        if not rule:
            continue
        while rule.startswith("*."):
            rule = rule[2:]
        rule = rule.rstrip(".")
        if not rule or len(rule) > _MAX_DOMAIN_LEN or any(ch.isspace() or ch in "/:@" for ch in rule):
            raise ToolsError("Enter plain domain names without paths or schemes.")  # words: draft
        cleaned.append(rule)
    return list(dict.fromkeys(cleaned))


def _is_loopback_ip(ip_text: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback


def _is_loopback_url(url: str | None) -> bool:
    origin = web_origin_of(url or "")
    if origin is None:
        return False
    _, host, _ = origin
    if host == "localhost" or host.endswith(".localhost"):
        return True
    return _is_loopback_ip(host)


def _server_line(server: ServerRecord, state: str) -> str:
    label = _STATE_LABELS.get(state, state.replace("_", " ").capitalize())
    parts = [label]
    count = len(server.tools)
    if state in ("off", "stopped") and server.transport == "stdio":
        parts.append("local command")  # words: draft
    elif count > 0 or state in ("ready", "sign_in_needed", "too_many_tools"):
        parts.append(f"{count} {'tool' if count == 1 else 'tools'}")  # words: draft
    if server.scope == "global":
        parts.append("global")  # words: draft
    elif server.projects:
        parts.append(Path(server.projects[0]).name or server.projects[0])
    else:
        parts.append("project")  # words: draft
    return ", ".join(parts)


def _merge_tools(
    existing: Sequence[ToolRecord], fresh: Sequence[McpTool]
) -> tuple[list[ToolRecord], list[str]]:
    previous = {item.name: item for item in existing}
    merged: list[ToolRecord] = []
    reset_names: list[str] = []
    fresh_names: set[str] = set()
    for tool in fresh:
        fresh_names.add(tool.name)
        prev = previous.get(tool.name)
        annotations = ToolAnnotations(read_only_hint=bool(tool.annotations.get("readOnlyHint")))
        if prev is None:
            merged.append(
                ToolRecord(
                    name=tool.name,
                    description=tool.description,
                    schema_hash=tool.schema_hash,
                    mode="ask",
                    allowed_schema_hash=None,
                    schema_changed=False,
                    enabled=True,
                    annotations=annotations,
                )
            )
            continue
        mode = prev.mode
        allowed_hash = prev.allowed_schema_hash
        changed = prev.schema_changed
        if prev.schema_hash != tool.schema_hash:
            # Always prune project-level grants when a tool schema changes, even if mode was "ask".
            reset_names.append(tool.name)
            if mode == "allow" or (allowed_hash is not None and allowed_hash != tool.schema_hash):
                mode = "ask"
                allowed_hash = None
                changed = True
        merged.append(
            ToolRecord(
                name=tool.name,
                description=tool.description,
                schema_hash=tool.schema_hash,
                mode=mode,
                allowed_schema_hash=allowed_hash,
                schema_changed=changed,
                enabled=prev.enabled,
                annotations=annotations,
            )
        )
    for name in previous:
        if name not in fresh_names:
            reset_names.append(name)
    return merged, list(dict.fromkeys(reset_names))


def _reset_tool_trust(tools: Sequence[ToolRecord]) -> list[ToolRecord]:
    reset: list[ToolRecord] = []
    for tool in tools:
        if tool.mode == "allow" or tool.allowed_schema_hash is not None:
            reset.append(
                tool.model_copy(
                    update={"mode": "ask", "allowed_schema_hash": None, "schema_changed": True}
                )
            )
        else:
            reset.append(tool)
    return reset


def _install_log_filter(scrubber: Any) -> None:
    for name in _MCP_LOGGER_NAMES:
        log = logging.getLogger(name)
        if not any(isinstance(flt, RedactingFilter) for flt in log.filters):
            log.addFilter(RedactingFilter(scrubber))


class ToolsStore:
    """Manages `~/.hypergravity/tools.json`, secret integration, skills, and MCP clients."""

    def __init__(
        self,
        path: Path | str | None = None,
        secrets_store: McpSecrets | None = None,
        oauth: OAuthManager | None = None,
        *,
        ip_resolver: IpResolver | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
        oauth_transport: httpx.AsyncBaseTransport | None = None,
        open_url: OpenUrl | None = None,
        client_factory: Callable[[ServerRecord, dict[str, Any]], Any] | None = None,
        on_prune_tools: Callable[[str, list[str] | None], Awaitable[None]] | None = None,
    ) -> None:
        self._path = Path(path) if path is not None else default_tools_path()
        self._secrets = secrets_store if secrets_store is not None else McpSecrets(default_secrets_dir())
        self._ip_resolver = ip_resolver
        self._http_transport = http_transport
        self._client_factory = client_factory
        self._on_prune_tools = on_prune_tools
        self._oauth = oauth if oauth is not None else OAuthManager(
            _SecretsOAuthStore(self._secrets),
            open_url=open_url,
            resolver=self._mcp_resolver(),
            transport=oauth_transport,
            scrubber=self.scrub_error,
        )
        self._config = ToolsConfig()
        self._corrupt_on_disk = False
        self._clients: dict[str, Any] = {}
        self._runtime: dict[str, _RuntimeState] = {}
        self._web_lock = asyncio.Lock()
        self._server_locks: dict[str, asyncio.Lock] = {}
        self._connect_tasks: dict[str, asyncio.Task[None]] = {}
        self._oauth_waiters: dict[str, asyncio.Task[None]] = {}
        self._generations: dict[str, int] = {}

    @property
    def path(self) -> Path:
        return self._path

    @property
    def secrets(self) -> McpSecrets:
        return self._secrets

    @property
    def config(self) -> ToolsConfig:
        return self._config

    def scrub_text(self, text: str) -> str:
        if not text:
            return text
        return without_secrets(self._secrets.scrubber.out_of(text))

    def scrub_error(self, text: str) -> str:
        if not text:
            return text
        return sanitize_error(text, scrubber=self.scrub_text)

    def _scrub_opt(self, text: str | None) -> str | None:
        return self.scrub_error(text) if text else None

    def _mcp_resolver(self) -> Callable[[str, int], Awaitable[list[tuple[Any, ...]]]] | None:
        if self._ip_resolver is None:
            return None
        resolver = self._ip_resolver

        async def _adapt(host: str, port: int) -> list[tuple[Any, ...]]:
            ips = await resolver(host, port)
            return [
                (socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, port))
                for ip in ips
            ]

        return _adapt

    def _bump_gen(self, server_id: str) -> int:
        gen = self._generations.get(server_id, 0) + 1
        self._generations[server_id] = gen
        return gen

    def _lock_for(self, server_id: str) -> asyncio.Lock:
        return self._server_locks.setdefault(server_id, asyncio.Lock())

    def _server(self, server_id: str) -> ServerRecord:
        for server in self._config.servers:
            if server.id == server_id:
                return server
        raise ToolsError("MCP server not found.", status_code=404)  # words: draft

    def _runtime_of(self, server: ServerRecord) -> _RuntimeState:
        default_state = "off" if not server.enabled else "stopped"
        return self._runtime.setdefault(server.id, _RuntimeState(default_state))

    async def start(self) -> None:
        await asyncio.to_thread(self._load_sync)
        _install_log_filter(self._secrets.scrubber)
        await asyncio.to_thread(self._secrets.load_scrubber)
        for server in self._config.servers:
            self._runtime[server.id] = _RuntimeState("off" if not server.enabled else "stopped")

    def _load_sync(self) -> None:
        if not self._path.exists():
            self._config = ToolsConfig()
            self._corrupt_on_disk = False
            return
        try:
            parsed = json.loads(self._path.read_text(encoding="utf-8"))
            self._config = ToolsConfig.model_validate(parsed)
            self._corrupt_on_disk = False
        except (OSError, ValueError, ValidationError) as exc:
            logger.warning("Could not read %s: %s", self._path, type(exc).__name__)
            # Never replace an unreadable opt-out or domain list with open access.
            self._config = ToolsConfig(web=WebConfig(enabled=False))
            self._corrupt_on_disk = True

    def _save(self) -> None:
        if self._corrupt_on_disk:
            raise ToolsError(
                f"Couldn’t read {self._path}. Fix or delete it before saving changes.",  # words: draft
                status_code=409,
            )
        payload = json.dumps(self._config.model_dump(), indent=2) + "\n"
        _write_private_file(self._path, payload)

    async def close(self) -> None:
        tasks = [*self._connect_tasks.values(), *self._oauth_waiters.values()]
        self._connect_tasks.clear()
        self._oauth_waiters.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        clients = list(self._clients.values())
        self._clients.clear()
        for client in clients:
            with suppress(Exception):
                await client.close()
        await self._oauth.close()

    def _cancel_tasks_nowait(self, server_id: str) -> None:
        current = asyncio.current_task()
        for bucket in (self._connect_tasks, self._oauth_waiters):
            task = bucket.pop(server_id, None)
            if task is not None and task is not current:
                task.cancel()

    async def _cancel_tasks(self, server_id: str) -> None:
        pending: list[asyncio.Task[None]] = []
        current = asyncio.current_task()
        for bucket in (self._connect_tasks, self._oauth_waiters):
            task = bucket.pop(server_id, None)
            if task is not None and task is not current:
                task.cancel()
                pending.append(task)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _close_client(self, server_id: str) -> None:
        client = self._clients.pop(server_id, None)
        if client is not None:
            with suppress(Exception):
                await client.close()

    async def _validate_url(self, raw_url: str, *, is_mac: bool, for_mcp: bool) -> str:
        cleaned = raw_url.strip()
        try:
            checked = await validate_web_url(
                cleaned,
                allow_loopback=True,
                require_https=True,
                resolver=self._ip_resolver,
            )
        except UnsafeURLError as exc:
            raise ToolsError(self.scrub_error(str(exc)), status_code=400) from exc
        if any(_is_loopback_ip(ip) for ip in checked.resolved_ips) and not is_mac:
            raise ToolsError(MAC_ONLY_DETAIL, status_code=403)
        if for_mcp:
            try:
                await validate_mcp_url(
                    cleaned,
                    allow_loopback=is_mac,
                    require_https=True,
                    resolver=self._mcp_resolver(),
                )
            except McpSsrfError as exc:
                raise ToolsError(self.scrub_error(str(exc)), status_code=400) from exc
        return cleaned

    def web_view(self) -> dict[str, Any]:
        web = self._config.web
        return {
            "enabled": web.enabled,
            "provider": web.provider,
            "custom_url": self._secrets.scrubber.out_of(web.custom_url) if web.custom_url else None,
            "has_secret": self._secrets.has_web_key(),
            "allowed_domains": list(web.allowed_domains),
            "blocked_domains": list(web.blocked_domains),
        }

    async def update_web(
        self,
        *,
        fields_set: set[str],
        enabled: bool | None = None,
        provider: WebProvider | None = None,
        custom_url: str | None = None,
        allowed_domains: Sequence[str] | None = None,
        blocked_domains: Sequence[str] | None = None,
        is_mac: bool,
    ) -> dict[str, Any]:
        validated_url: str | None = None
        if "custom_url" in fields_set and custom_url is not None and custom_url.strip():
            validated_url = await self._validate_url(custom_url, is_mac=is_mac, for_mcp=False)
        cleaned_allowed = None if allowed_domains is None else _clean_domains(allowed_domains)
        cleaned_blocked = None if blocked_domains is None else _clean_domains(blocked_domains)

        async with self._web_lock:
            old = self._config.web
            new_enabled = old.enabled if enabled is None else enabled
            new_provider = old.provider if provider is None else provider
            new_url = old.custom_url
            origin_changed = False
            if "custom_url" in fields_set:
                new_url = validated_url
                origin_changed = web_origin_of(old.custom_url or "") is not None and not web_same_origin(
                    old.custom_url or "", new_url or ""
                )
            new_allowed = old.allowed_domains if cleaned_allowed is None else cleaned_allowed
            new_blocked = old.blocked_domains if cleaned_blocked is None else cleaned_blocked
            if new_provider == "custom" and new_enabled and not new_url:
                raise ToolsError("Set a custom search address first.", status_code=400)  # words: draft
            if origin_changed:
                try:
                    await asyncio.to_thread(self._secrets.clear_web_key)
                except SecretStoreError as exc:
                    raise ToolsError(self.scrub_error(str(exc)), status_code=409) from exc
            previous = self._config.web
            self._config.web = WebConfig(
                enabled=new_enabled,
                provider=new_provider,
                custom_url=new_url,
                allowed_domains=new_allowed,
                blocked_domains=new_blocked,
            )
            try:
                self._save()
            except Exception:
                self._config.web = previous
                raise
            return self.web_view()

    async def set_web_secret(self, *, key: str | None, clear: bool) -> dict[str, bool]:
        if clear and key is not None:
            raise ToolsError("Provide an API key or clear it, not both.", status_code=400)  # words: draft
        if not clear and key is None:
            raise ToolsError("API key can’t be empty.", status_code=400)  # words: draft
        try:
            if clear:
                await asyncio.to_thread(self._secrets.clear_web_key)
            else:
                cleaned = _clean_secret_value(key, "API key")
                await asyncio.to_thread(self._secrets.set_web_key, cleaned)
        except SecretStoreError as exc:
            raise ToolsError(self.scrub_error(str(exc)), status_code=409) from exc
        return {"has_secret": self._secrets.has_web_key()}

    def _resolved_status(self, server: ServerRecord) -> tuple[str, str | None]:
        oauth_state = self._oauth.state_of(server.id)
        if oauth_state is not None and oauth_state.state in ("starting", "waiting"):
            return "signing_in", None
        runtime = self._runtime_of(server)
        if not server.enabled:
            state = "stopped" if runtime.state == "stopped" else "off"
            return state, self._scrub_opt(runtime.last_error)
        state = runtime.state
        last_error = runtime.last_error
        if state in ("ready", "too_many_tools"):
            client = self._clients.get(server.id)
            client_state = getattr(client, "state", None) if client is not None else None
            if client_state == "failed":
                state = "failed"
                last_error = getattr(client, "last_error", None) or last_error
            elif client_state == "stopped":
                state = "stopped"
        return state, self._scrub_opt(last_error)

    def _effective_state(self, server: ServerRecord) -> str:
        return self._resolved_status(server)[0]

    def _sign_in_view(self, server: ServerRecord) -> dict[str, Any] | None:
        oauth_state = self._oauth.state_of(server.id)
        if oauth_state is None or oauth_state.state == "ready":
            return None
        return {
            "state": oauth_state.state,
            "on": "mac",
            "link": oauth_state.link,
            "code": None,
            "line": self.scrub_error(oauth_state.line),
        }

    def _process_view(self, server: ServerRecord) -> dict[str, Any] | None:
        client = self._clients.get(server.id)
        info = getattr(client, "process_info", None) if client is not None else None
        if info is None:
            return None
        return {"pid": info.pid, "rss": info.rss, "started_at": info.started_at}

    def _serialize_server(self, server: ServerRecord, *, detail: bool = False) -> dict[str, Any]:
        state, last_error = self._resolved_status(server)
        scrubber = self._secrets.scrubber
        changed_count = sum(1 for tool in server.tools if tool.schema_changed)
        data: dict[str, Any] = {
            "id": server.id,
            "name": server.name,
            "transport": server.transport,
            "enabled": server.enabled,
            "state": state,
            "line": _server_line(server, state),
            "last_error": last_error,
            "url": scrubber.out_of(server.url) if server.url else None,
            "command": scrubber.out_of(server.command) if server.command else None,
            "auth_kind": server.auth_kind,
            "has_secret": self._secrets.has_server_secret(server.id),
            "sign_in_on": ["mac"] if server.transport == "http" and server.auth_kind == "oauth" else [],
            "sign_in": self._sign_in_view(server),
            "scope": server.scope,
            "projects": list(server.projects),
            "timeout_seconds": server.timeout_seconds,
            "tool_count": len(server.tools),
            "too_many_tools": server.too_many_tools,
            "schema_changed_count": changed_count,
            "process": self._process_view(server),
            "agent_support": dict(_AGENT_SUPPORT),
        }
        if detail:
            data["args"] = [scrubber.out_of(arg) for arg in server.args]
            data["env_keys"] = list(server.env_keys)
            data["header_name"] = server.header_name
            data["client_id"] = server.client_id
            data["listed_tool_count"] = server.listed_tool_count
            data["tools"] = [
                {
                    "name": tool.name,
                    "description": self.scrub_text(tool.description),
                    "mode": tool.mode,
                    "schema_hash": tool.schema_hash,
                    "schema_changed": tool.schema_changed,
                    "enabled": tool.enabled,
                    "annotations": {"read_only_hint": tool.annotations.read_only_hint},
                }
                for tool in server.tools
            ]
        return data

    async def server_view(self, server_id: str, *, detail: bool = False) -> dict[str, Any]:
        server = self._server(server_id)
        if detail and server.transport == "stdio":
            client = self._clients.get(server_id)
            if client is not None and hasattr(client, "refresh_process_info"):
                with suppress(Exception):
                    await client.refresh_process_info()
        return self._serialize_server(server, detail=detail)

    def _check_phone_server_fields(
        self,
        *,
        is_mac: bool,
        fields_set: set[str],
        transport: str | None,
        command: str | None,
        args: Sequence[str] | None,
        env_keys: Sequence[str] | None,
        auth_kind: str | None,
    ) -> None:
        if is_mac:
            return
        if transport == "stdio" or auth_kind == "env":
            raise ToolsError(MAC_ONLY_DETAIL, status_code=403)
        if "command" in fields_set and command is not None:
            raise ToolsError(MAC_ONLY_DETAIL, status_code=403)
        if "args" in fields_set and args is not None:
            raise ToolsError(MAC_ONLY_DETAIL, status_code=403)
        if "env_keys" in fields_set and env_keys is not None:
            raise ToolsError(MAC_ONLY_DETAIL, status_code=403)

    async def create_server(
        self,
        *,
        fields_set: set[str],
        name: str,
        transport: Transport,
        command: str | None = None,
        args: Sequence[str] | None = None,
        env_keys: Sequence[str] | None = None,
        url: str | None = None,
        header_name: str | None = None,
        auth_kind: AuthKind | None = None,
        client_id: str | None = None,
        scope: Scope = "global",
        projects: Sequence[str] | None = None,
        timeout_seconds: int | None = None,
        enabled: bool = True,
        is_mac: bool,
    ) -> dict[str, Any]:
        self._check_phone_server_fields(
            is_mac=is_mac,
            fields_set=fields_set,
            transport=transport,
            command=command,
            args=args,
            env_keys=env_keys,
            auth_kind=auth_kind,
        )
        clean_name = _clean_name(name)
        clean_projects = _clean_projects(projects)
        clean_timeout = _clean_timeout(timeout_seconds)
        clean_header = _clean_header_name(header_name)
        clean_client = _clean_client_id(client_id)

        if transport == "http":
            if auth_kind == "env":
                raise ToolsError("Environment key sign-in is only for local command MCP servers.", status_code=400)  # words: draft
            if not url or not url.strip():
                raise ToolsError("Enter a server address.", status_code=400)  # words: draft
            clean_url = await self._validate_url(url, is_mac=is_mac, for_mcp=True)
            resolved_auth: AuthKind = auth_kind or ("header" if clean_header else "none")
            server = ServerRecord(
                id=f"srv_{secrets.token_hex(6)}",
                name=clean_name,
                transport="http",
                enabled=enabled,
                url=clean_url,
                header_name=clean_header,
                auth_kind=resolved_auth,
                client_id=clean_client,
                scope=scope,
                projects=clean_projects,
                timeout_seconds=clean_timeout,
            )
        else:
            if auth_kind in ("oauth", "header"):
                raise ToolsError("OAuth and header sign-in are only for HTTP MCP servers.", status_code=400)  # words: draft
            clean_cmd = _clean_command(command)
            clean_arg_list = _clean_args(args)
            clean_env_list = _clean_env_keys(env_keys)
            resolved_auth = auth_kind or ("env" if clean_env_list else "none")
            server = ServerRecord(
                id=f"srv_{secrets.token_hex(6)}",
                name=clean_name,
                transport="stdio",
                enabled=enabled,
                command=clean_cmd,
                args=clean_arg_list,
                env_keys=clean_env_list,
                auth_kind=resolved_auth,
                scope=scope,
                projects=clean_projects,
                timeout_seconds=clean_timeout,
            )

        self._config.servers.append(server)
        try:
            self._save()
        except Exception:
            self._config.servers.pop()
            raise
        self._runtime[server.id] = _RuntimeState("connecting" if enabled else "off")
        if enabled:
            self._schedule_connect(server.id)
        return self._serialize_server(server, detail=True)

    async def update_server(
        self,
        server_id: str,
        *,
        fields_set: set[str],
        name: str | None = None,
        transport: Transport | None = None,
        command: str | None = None,
        args: Sequence[str] | None = None,
        env_keys: Sequence[str] | None = None,
        url: str | None = None,
        header_name: str | None = None,
        auth_kind: AuthKind | None = None,
        client_id: str | None = None,
        scope: Scope | None = None,
        projects: Sequence[str] | None = None,
        timeout_seconds: int | None = None,
        enabled: bool | None = None,
        tool_policies: Mapping[str, Mapping[str, Any]] | None = None,
        is_mac: bool,
    ) -> tuple[dict[str, Any], bool, list[str]]:
        peek = self._server(server_id)
        self._check_phone_server_fields(
            is_mac=is_mac,
            fields_set=fields_set,
            transport=transport,
            command=command,
            args=args,
            env_keys=env_keys,
            auth_kind=auth_kind,
        )
        if transport is not None and transport != peek.transport:
            raise ToolsError("Remove and re-add the MCP server to change its connection type.", status_code=400)  # words: draft

        static_updates: dict[str, Any] = {}
        if name is not None:
            static_updates["name"] = _clean_name(name)
        if scope is not None:
            static_updates["scope"] = scope
        if projects is not None:
            static_updates["projects"] = _clean_projects(projects)
        if timeout_seconds is not None:
            static_updates["timeout_seconds"] = _clean_timeout(timeout_seconds)
        if enabled is not None:
            static_updates["enabled"] = enabled
        cleaned_header = _clean_header_name(header_name) if "header_name" in fields_set else None
        if "client_id" in fields_set:
            static_updates["client_id"] = _clean_client_id(client_id)
        clean_url: str | None = None
        if "url" in fields_set and url is not None:
            if peek.transport != "http":
                raise ToolsError("Addresses are only for HTTP MCP servers.", status_code=400)  # words: draft
            clean_url = await self._validate_url(url, is_mac=is_mac, for_mcp=True)
        clean_cmd = _clean_command(command) if "command" in fields_set and command is not None else None
        clean_arg_list = _clean_args(args) if "args" in fields_set and args is not None else None
        clean_env_list = _clean_env_keys(env_keys) if "env_keys" in fields_set and env_keys is not None else None
        if tool_policies is not None and len(tool_policies) > _MAX_TOOL_POLICIES:
            raise ToolsError(f"At most {_MAX_TOOL_POLICIES} tool policies are allowed.")  # words: draft

        origin_changed = False
        pruned_tools: list[str] = []
        async with self._lock_for(server_id):
            index = next((i for i, item in enumerate(self._config.servers) if item.id == server_id), None)
            if index is None:
                raise ToolsError("MCP server not found.", status_code=404)  # words: draft
            old_server = self._config.servers[index]
            if transport is not None and transport != old_server.transport:
                raise ToolsError("Remove and re-add the MCP server to change its connection type.", status_code=400)  # words: draft
            updates = dict(static_updates)
            if "header_name" in fields_set:
                if old_server.transport != "http" and header_name:
                    raise ToolsError("Headers are only for HTTP MCP servers.", status_code=400)  # words: draft
                updates["header_name"] = cleaned_header
            if auth_kind is not None:
                if old_server.transport == "http" and auth_kind == "env":
                    raise ToolsError("Environment key sign-in is only for local command MCP servers.", status_code=400)  # words: draft
                if old_server.transport == "stdio" and auth_kind in ("oauth", "header"):
                    raise ToolsError("OAuth and header sign-in are only for HTTP MCP servers.", status_code=400)  # words: draft
                updates["auth_kind"] = auth_kind

            conn_changed = False
            if clean_url is not None:
                if old_server.transport != "http":
                    raise ToolsError("Addresses are only for HTTP MCP servers.", status_code=400)  # words: draft
                origin_changed = not web_same_origin(old_server.url or "", clean_url)
                conn_changed = clean_url != old_server.url
                updates["url"] = clean_url
            if clean_cmd is not None:
                if old_server.transport != "stdio":
                    raise ToolsError("Commands are only for local command MCP servers.", status_code=400)  # words: draft
                if clean_cmd != old_server.command:
                    origin_changed = conn_changed = True
                updates["command"] = clean_cmd
            if clean_arg_list is not None:
                if old_server.transport != "stdio":
                    raise ToolsError("Arguments are only for local command MCP servers.", status_code=400)  # words: draft
                if clean_arg_list != old_server.args:
                    origin_changed = conn_changed = True
                updates["args"] = clean_arg_list
            if clean_env_list is not None:
                if old_server.transport != "stdio":
                    raise ToolsError("Environment keys are only for local command MCP servers.", status_code=400)  # words: draft
                if clean_env_list != old_server.env_keys:
                    origin_changed = conn_changed = True
                updates["env_keys"] = clean_env_list

            # Only touch tools when policies change or endpoint resets trust so refreshes aren't reverted.
            if tool_policies is not None or origin_changed:
                updated_tools = list(old_server.tools)
                if tool_policies is not None:
                    by_name = {tool.name: idx for idx, tool in enumerate(updated_tools)}
                    for tool_name, policy in tool_policies.items():
                        if tool_name not in by_name:
                            raise ToolsError(f"Tool “{tool_name}” not found.", status_code=400)  # words: draft
                        idx = by_name[tool_name]
                        current_tool = updated_tools[idx]
                        mode = policy.get("mode")
                        tool_enabled = policy.get("enabled")
                        patch_fields: dict[str, Any] = {}
                        if mode is not None:
                            if mode == "allow" and not current_tool.schema_hash:
                                raise ToolsError("Refresh this MCP server’s tools before allowing them.", status_code=400)  # words: draft
                            patch_fields["mode"] = mode
                            patch_fields["schema_changed"] = False
                            patch_fields["allowed_schema_hash"] = current_tool.schema_hash if mode == "allow" else None
                            if mode != "allow":
                                pruned_tools.append(tool_name)
                        if tool_enabled is not None:
                            patch_fields["enabled"] = bool(tool_enabled)
                        if patch_fields:
                            updated_tools[idx] = current_tool.model_copy(update=patch_fields)
                # Reset trust after tool_policies so one PATCH cannot re-allow across an endpoint change.
                if origin_changed:
                    updated_tools = _reset_tool_trust(updated_tools)
                updates["tools"] = updated_tools

            was_enabled = old_server.enabled
            updated = old_server.model_copy(update=updates)
            if origin_changed:
                await self._oauth.cancel(server_id)
                try:
                    await asyncio.to_thread(self._secrets.delete_server_secrets, server_id)
                except SecretStoreError as exc:
                    raise ToolsError(self.scrub_error(str(exc)), status_code=409) from exc

            self._config.servers[index] = updated
            try:
                self._save()
            except Exception:
                self._config.servers[index] = old_server
                raise

            if origin_changed:
                self._bump_gen(server_id)
                self._cancel_tasks_nowait(server_id)
                await self._close_client(server_id)
                with suppress(SecretStoreError):
                    await self._oauth.delete_server(server_id)
                self._runtime[server_id] = _RuntimeState("connecting" if updated.enabled else "off")
            elif conn_changed or "header_name" in fields_set or "auth_kind" in fields_set:
                self._bump_gen(server_id)
                self._cancel_tasks_nowait(server_id)
                await self._close_client(server_id)
                if updated.enabled:
                    self._runtime[server_id] = _RuntimeState("connecting")
            elif not updated.enabled:
                self._bump_gen(server_id)
                self._cancel_tasks_nowait(server_id)
                await self._close_client(server_id)
                await self._oauth.cancel(server_id)
                self._runtime[server_id] = _RuntimeState("off")
            elif not was_enabled and updated.enabled:
                self._runtime[server_id] = _RuntimeState("connecting")

            should_connect = updated.enabled and (
                origin_changed
                or conn_changed
                or "header_name" in fields_set
                or "auth_kind" in fields_set
                or not was_enabled
            )
            if should_connect:
                self._schedule_connect(server_id)
            view = self._serialize_server(updated, detail=True)

        if self._on_prune_tools is not None and (origin_changed or pruned_tools):
            try:
                await self._on_prune_tools(server_id, None if origin_changed else pruned_tools)
            except Exception:
                logger.warning("Could not prune allowed tools for %s", server_id, exc_info=True)
        return view, origin_changed, pruned_tools

    async def delete_server(self, server_id: str) -> bool:
        _ = self._server(server_id)
        self._bump_gen(server_id)
        await self._cancel_tasks(server_id)
        secret_error: SecretStoreError | None = None
        async with self._lock_for(server_id):
            index = next((i for i, item in enumerate(self._config.servers) if item.id == server_id), None)
            if index is None:
                raise ToolsError("MCP server not found.", status_code=404)  # words: draft
            removed = self._config.servers.pop(index)
            try:
                self._save()
            except Exception:
                self._config.servers.insert(index, removed)
                raise
            await self._close_client(server_id)
            with suppress(SecretStoreError):
                await self._oauth.delete_server(server_id)
            try:
                await asyncio.to_thread(self._secrets.delete_server_secrets, server_id)
            except SecretStoreError as exc:
                secret_error = exc
            self._runtime.pop(server_id, None)
            self._server_locks.pop(server_id, None)
        if self._on_prune_tools is not None:
            try:
                await self._on_prune_tools(server_id, None)
            except Exception:
                logger.warning("Could not prune allowed tools for %s", server_id, exc_info=True)
        if secret_error is not None:
            raise ToolsError(self.scrub_error(str(secret_error)), status_code=409) from secret_error
        return True

    async def stop_server(self, server_id: str) -> dict[str, Any]:
        _ = self._server(server_id)
        self._bump_gen(server_id)
        await self._cancel_tasks(server_id)
        async with self._lock_for(server_id):
            index = next((i for i, item in enumerate(self._config.servers) if item.id == server_id), None)
            if index is None:
                raise ToolsError("MCP server not found.", status_code=404)  # words: draft
            old_server = self._config.servers[index]
            updated = old_server.model_copy(update={"enabled": False})
            self._config.servers[index] = updated
            try:
                self._save()
            except Exception:
                self._config.servers[index] = old_server
                raise
            await self._close_client(server_id)
            await self._oauth.cancel(server_id)
            self._runtime[server_id] = _RuntimeState("stopped")
            return self._serialize_server(updated, detail=True)

    async def retry_server(self, server_id: str) -> dict[str, Any]:
        _ = self._server(server_id)
        gen = self._bump_gen(server_id)
        await self._cancel_tasks(server_id)
        await self._connect_now(server_id, gen=gen, enable=True)
        return await self.server_view(server_id, detail=True)

    async def set_server_secret(
        self,
        server_id: str,
        *,
        header: str | None,
        value: str | None,
        env: Mapping[str, str] | None,
        is_mac: bool,
    ) -> dict[str, Any]:
        if env is not None and not is_mac:
            raise ToolsError(MAC_ONLY_DETAIL, status_code=403)
        if (header is None) == (env is None):
            raise ToolsError("Provide either a header or environment key values.", status_code=400)  # words: draft
        server = self._server(server_id)

        if env is not None:
            if server.transport != "stdio":
                raise ToolsError("Environment keys are only for local command MCP servers.", status_code=400)  # words: draft
            if not env or len(env) > _MAX_ENV_KEYS:
                raise ToolsError("Provide 1 to 64 environment keys.", status_code=400)  # words: draft
            cleaned_env: dict[str, str] = {}
            for raw_key, raw_val in env.items():
                key = _clean_env_name(raw_key)
                if not isinstance(raw_val, str) or len(raw_val) > _MAX_SECRET_LEN or "\0" in raw_val:
                    raise ToolsError("Environment key values must be plain text and within the length limit.", status_code=400)  # words: draft
                cleaned_env[key] = raw_val
            self._bump_gen(server_id)
            await self._cancel_tasks(server_id)
            async with self._lock_for(server_id):
                server = self._server(server_id)
                try:
                    names = await asyncio.to_thread(self._secrets.set_server_env, server_id, cleaned_env)
                except SecretStoreError as exc:
                    raise ToolsError(self.scrub_error(str(exc)), status_code=409) from exc
                merged_keys = list(dict.fromkeys([*server.env_keys, *cleaned_env.keys()]))
                new_auth: AuthKind = "env" if server.auth_kind == "none" else server.auth_kind
                updated = self._replace_server(server_id, env_keys=merged_keys, auth_kind=new_auth)
                if server_id in self._clients:
                    await self._close_client(server_id)
                    self._runtime[server_id] = _RuntimeState("stopped" if updated.enabled else "off")
            return {"has_secret": True, "secret_names": names}

        assert header is not None
        if server.transport != "http":
            raise ToolsError("Headers are only for HTTP MCP servers.", status_code=400)  # words: draft
        clean_header = _clean_header_name(header)
        if not clean_header:
            raise ToolsError("Header name can’t be empty.", status_code=400)  # words: draft
        clean_value = _clean_secret_value(value, "Header value")
        self._bump_gen(server_id)
        await self._cancel_tasks(server_id)
        async with self._lock_for(server_id):
            server = self._server(server_id)
            try:
                names = await asyncio.to_thread(
                    self._secrets.set_server_header, server_id, clean_header, clean_value
                )
            except SecretStoreError as exc:
                raise ToolsError(self.scrub_error(str(exc)), status_code=409) from exc
            new_auth = "header" if server.auth_kind == "none" else server.auth_kind
            header_name = server.header_name or clean_header
            updated = self._replace_server(server_id, header_name=header_name, auth_kind=new_auth)
            if server_id in self._clients:
                await self._close_client(server_id)
                self._runtime[server_id] = _RuntimeState("stopped" if updated.enabled else "off")
        return {"has_secret": True, "secret_names": names}

    def _replace_server(self, server_id: str, **updates: Any) -> ServerRecord:
        index = next((i for i, item in enumerate(self._config.servers) if item.id == server_id), None)
        if index is None:
            raise ToolsError("MCP server not found.", status_code=404)  # words: draft
        old = self._config.servers[index]
        updated = old.model_copy(update=updates)
        self._config.servers[index] = updated
        try:
            self._save()
        except Exception:
            self._config.servers[index] = old
            raise
        return updated

    def _schedule_connect(self, server_id: str) -> None:
        gen = self._bump_gen(server_id)
        prev = self._connect_tasks.pop(server_id, None)
        if prev is not None:
            prev.cancel()

        async def _run() -> None:
            try:
                await self._connect_now(server_id, gen=gen, enable=False)
            except asyncio.CancelledError:
                raise
            finally:
                if self._connect_tasks.get(server_id) is task:
                    self._connect_tasks.pop(server_id, None)

        task = asyncio.create_task(_run())
        self._connect_tasks[server_id] = task

    def _build_client(self, server: ServerRecord, server_secrets: dict[str, Any]) -> Any:
        if self._client_factory is not None:
            return self._client_factory(server, server_secrets)
        if server.transport == "stdio":
            raw_env = server_secrets.get("env") or {}
            env_map = {
                k: v for k, v in raw_env.items() if isinstance(k, str) and isinstance(v, str) and not is_risky(k)
            }
            return StdioMcpClient(
                server.command or "",
                server.args,
                env=env_map,
                timeout_seconds=server.timeout_seconds,
                scrubber=self.scrub_text,
            )
        headers = {
            k: v for k, v in (server_secrets.get("headers") or {}).items()
            if isinstance(k, str) and isinstance(v, str)
        }
        allow_loopback = _is_loopback_url(server.url)
        use_oauth = server.auth_kind == "oauth" or (
            not any(k.lower() == "authorization" for k in headers) and bool(server_secrets.get("oauth"))
        )

        async def _auth_header() -> str | None:
            token = await self._oauth.get_access_token(server.id, allow_loopback=allow_loopback)
            return f"Bearer {token}" if token else None

        async def _on_401(_www_auth: str | None) -> bool:
            return await self._oauth.refresh_after_unauthorized(server.id, allow_loopback=allow_loopback)

        return HttpMcpClient(
            server.url or "",
            headers=headers,
            sensitive_header_names=tuple(headers.keys()),
            auth_header_provider=_auth_header if use_oauth else None,
            on_unauthorized=_on_401 if use_oauth else None,
            timeout_seconds=server.timeout_seconds,
            allow_loopback=allow_loopback,
            resolver=self._mcp_resolver(),
            transport=self._http_transport,
            scrubber=self.scrub_text,
        )

    async def _connect_now(self, server_id: str, *, gen: int, enable: bool) -> None:
        saved = False
        reset_names: list[str] = []
        async with self._lock_for(server_id):
            if self._generations.get(server_id) != gen:
                return
            index = next((i for i, item in enumerate(self._config.servers) if item.id == server_id), None)
            if index is None:
                return
            server = self._config.servers[index]
            if enable and not server.enabled:
                old = server
                server = server.model_copy(update={"enabled": True})
                self._config.servers[index] = server
                try:
                    self._save()
                except Exception:
                    self._config.servers[index] = old
                    raise
            if not server.enabled:
                return
            await self._close_client(server_id)
            self._runtime[server_id] = _RuntimeState("connecting")
            try:
                server_secrets = await asyncio.to_thread(self._secrets.get_server_secrets, server_id) or {}
            except SecretStoreError as exc:
                self._runtime[server_id] = _RuntimeState("failed", self.scrub_error(str(exc)))
                return
            client = self._build_client(server, server_secrets)
            try:
                await client.connect()
                tool_list = await client.list_tools()
            except McpAuthError as exc:
                with suppress(Exception):
                    await client.close()
                if self._generations.get(server_id) != gen:
                    return
                oauth_state = self._oauth.state_of(server_id)
                refresh_failed = (
                    server.auth_kind == "oauth"
                    and oauth_state is not None
                    and oauth_state.state == "failed"
                    and oauth_state.line == "Sign-in needed."
                )
                state = "sign_in_needed" if (exc.status_code == 401 or refresh_failed) else "failed"
                self._runtime[server_id] = _RuntimeState(state, self.scrub_error(str(exc)))
                return
            except (McpError, SecretStoreError) as exc:
                with suppress(Exception):
                    await client.close()
                if self._generations.get(server_id) != gen:
                    return
                self._runtime[server_id] = _RuntimeState("failed", self.scrub_error(str(exc)))
                return
            except asyncio.CancelledError:
                with suppress(Exception):
                    await client.close()
                raise
            except Exception:
                logger.exception("MCP server %s failed to start", server_id)
                with suppress(Exception):
                    await client.close()
                if self._generations.get(server_id) != gen:
                    return
                self._runtime[server_id] = _RuntimeState(
                    "failed", self.scrub_error(words.server_did_not_start(server.name))
                )
                return

            if self._generations.get(server_id) != gen:
                with suppress(Exception):
                    await client.close()
                return
            self._clients[server_id] = client
            index = next((i for i, item in enumerate(self._config.servers) if item.id == server_id), None)
            if index is not None:
                current = self._config.servers[index]
                merged_tools, reset_names = _merge_tools(current.tools, tool_list.tools)
                updated = current.model_copy(
                    update={
                        "tools": merged_tools,
                        "listed_tool_count": tool_list.listed_count,
                        "too_many_tools": tool_list.too_many_tools or tool_list.listed_count > MAX_TOOLS,
                    }
                )
                self._config.servers[index] = updated
                try:
                    self._save()
                    saved = True
                except ToolsError:
                    saved = False
                state = "too_many_tools" if updated.too_many_tools else "ready"
                self._runtime[server_id] = _RuntimeState(state)

        if saved and reset_names and self._on_prune_tools is not None:
            try:
                await self._on_prune_tools(server_id, reset_names)
            except Exception:
                logger.warning("Could not prune allowed tools for %s", server_id, exc_info=True)

    async def start_sign_in(self, server_id: str) -> dict[str, Any]:
        _ = self._server(server_id)
        gen = self._bump_gen(server_id)
        await self._cancel_tasks(server_id)
        async with self._lock_for(server_id):
            if self._generations.get(server_id) != gen:
                raise ToolsError("The MCP server changed while starting sign-in. Try again.", status_code=409)  # words: draft
            server = self._server(server_id)
            if server.transport != "http" or server.auth_kind not in ("oauth", "none"):
                raise ToolsError("OAuth sign-in is only for HTTP MCP servers using OAuth or no sign-in.", status_code=400)  # words: draft
            server_url = server.url or ""
            client_id = server.client_id
        try:
            view = await self._oauth.start(
                server_id,
                server_url,
                client_id=client_id,
                allow_loopback=_is_loopback_url(server_url),
            )
        except McpSsrfError as exc:
            async with self._lock_for(server_id):
                if self._generations.get(server_id) == gen and any(s.id == server_id for s in self._config.servers):
                    self._runtime[server_id] = _RuntimeState("failed", self.scrub_error(str(exc)))
            raise ToolsError(self.scrub_error(str(exc)), status_code=400) from exc
        except McpError as exc:
            async with self._lock_for(server_id):
                if self._generations.get(server_id) == gen and any(s.id == server_id for s in self._config.servers):
                    self._runtime[server_id] = _RuntimeState("failed", self.scrub_error(str(exc)))
            raise ToolsError(self.scrub_error(str(exc)), status_code=409) from exc

        async def _watch() -> None:
            try:
                tokens = await self._oauth.wait(server_id)
                if self._generations.get(server_id) != gen:
                    return
                oauth_state = self._oauth.state_of(server_id)
                if oauth_state is not None and oauth_state.state == "ready" and tokens is not None:
                    await self._connect_now(server_id, gen=gen, enable=True)
                elif oauth_state is not None and oauth_state.state == "failed":
                    async with self._lock_for(server_id):
                        if self._generations.get(server_id) == gen and any(
                            s.id == server_id for s in self._config.servers
                        ):
                            self._runtime[server_id] = _RuntimeState(
                                "failed", self.scrub_error(oauth_state.line)
                            )
            except asyncio.CancelledError:
                raise
            finally:
                if self._oauth_waiters.get(server_id) is task:
                    self._oauth_waiters.pop(server_id, None)

        async with self._lock_for(server_id):
            current = next((s for s in self._config.servers if s.id == server_id), None)
            if current is None:
                await self._oauth.cancel(server_id)
                raise ToolsError("MCP server not found.", status_code=404)  # words: draft
            if self._generations.get(server_id) != gen:
                await self._oauth.cancel(server_id)
                raise ToolsError("The MCP server changed while starting sign-in. Try again.", status_code=409)  # words: draft
            if current.auth_kind != "oauth":
                self._replace_server(server_id, auth_kind="oauth")
            self._runtime[server_id] = _RuntimeState("signing_in")
            task = asyncio.create_task(_watch())
            self._oauth_waiters[server_id] = task
        return {
            "state": view.state,
            "on": "mac",
            "link": view.link,
            "code": None,
            "line": self.scrub_error(view.line),
        }

    async def cancel_sign_in(self, server_id: str) -> dict[str, Any]:
        server = self._server(server_id)
        self._bump_gen(server_id)
        await self._cancel_tasks(server_id)
        await self._oauth.cancel(server_id)
        if self._runtime_of(server).state == "signing_in":
            self._runtime[server_id] = _RuntimeState(
                "sign_in_needed" if server.enabled else "off"
            )
        return await self.server_view(server_id, detail=True)

    def _skill_overrides(self) -> dict[str, dict[str, Any]]:
        return {
            sid: override.model_dump(exclude_none=True)
            for sid, override in self._config.skills.items()
        }

    def _scan_skills_sync(self, project: str | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        result = discover_skills(
            project=project,
            extra_folders=self._config.skill_folders,
            overrides=self._skill_overrides(),
        )
        scrubber = self._secrets.scrubber
        skills = [
            {**skill.model_dump(), "description": scrubber.out_of(skill.description)}
            for skill in result.skills
        ]
        folders = [folder.model_dump() for folder in result.skill_folders]
        return skills, folders

    def _find_skill_sync(
        self,
        skill_id: str,
        *,
        project: str | None = None,
        known_projects: Sequence[str] = (),
    ) -> SkillSummary:
        candidates: list[str | None] = [project] if project is not None else [None, *known_projects]
        overrides = self._skill_overrides()
        for candidate in dict.fromkeys(candidates):
            found = discover_skills(
                project=candidate,
                extra_folders=self._config.skill_folders,
                overrides=overrides,
            )
            for skill in found.skills:
                if skill.id == skill_id:
                    return skill
        raise ToolsError("Skill not found.", status_code=404)  # words: draft

    async def find_skill(
        self,
        skill_id: str,
        *,
        project: str | None = None,
        known_projects: Sequence[str] = (),
    ) -> SkillSummary:
        return await asyncio.to_thread(
            self._find_skill_sync, skill_id, project=project, known_projects=known_projects
        )

    async def skill_detail(
        self,
        skill_id: str,
        *,
        project: str | None = None,
        known_projects: Sequence[str] = (),
    ) -> dict[str, Any]:
        skill = await self.find_skill(skill_id, project=project, known_projects=known_projects)
        try:
            detail: SkillDetail = await asyncio.to_thread(get_skill_detail, skill)
        except FileNotFoundError as exc:
            raise ToolsError("Skill not found.", status_code=404) from exc  # words: draft
        scrubber = self._secrets.scrubber
        data = detail.model_dump()
        data["description"] = scrubber.out_of(detail.description)
        data["body"] = scrubber.out_of(detail.body)
        data["size_bytes"] = detail.total_bytes
        return data

    async def update_skill(
        self,
        skill_id: str,
        *,
        enabled: bool | None = None,
        is_hidden: bool | None = None,
        scope: Scope | None = None,
        projects: Sequence[str] | None = None,
        project: str | None = None,
        known_projects: Sequence[str] = (),
    ) -> dict[str, Any]:
        _ = await self.find_skill(skill_id, project=project, known_projects=known_projects)
        previous = self._config.skills.get(skill_id)
        current = previous.model_copy() if previous is not None else SkillOverride()
        updates: dict[str, Any] = {}
        if enabled is not None:
            updates["enabled"] = enabled
        if is_hidden is not None:
            updates["is_hidden"] = is_hidden
        if scope is not None:
            updates["scope"] = scope
        if projects is not None:
            updates["projects"] = _clean_projects(projects)
        self._config.skills[skill_id] = current.model_copy(update=updates)
        try:
            self._save()
        except Exception:
            if previous is None:
                self._config.skills.pop(skill_id, None)
            else:
                self._config.skills[skill_id] = previous
            raise
        refreshed = await self.find_skill(skill_id, project=project, known_projects=known_projects)
        return {**refreshed.model_dump(), "description": self._secrets.scrubber.out_of(refreshed.description)}

    def add_skill_folder(self, raw_path: str) -> dict[str, bool]:
        cleaned = raw_path.strip()
        if not cleaned or "\0" in cleaned:
            raise ToolsError("Choose an existing folder.", status_code=400)  # words: draft
        folder = Path(cleaned).expanduser()
        if not folder.is_absolute() or not folder.is_dir():
            raise ToolsError("Choose an existing folder.", status_code=400)  # words: draft
        real = os.path.realpath(str(folder))
        if real not in self._config.skill_folders:
            self._config.skill_folders.append(real)
            try:
                self._save()
            except Exception:
                self._config.skill_folders.pop()
                raise
        return {"looking": True}

    def remove_skill_folder(self, raw_path: str) -> dict[str, bool]:
        cleaned = raw_path.strip()
        real = os.path.realpath(str(Path(cleaned).expanduser())) if cleaned else ""
        index = next(
            (i for i, item in enumerate(self._config.skill_folders) if item in (cleaned, real)),
            None,
        )
        if index is None:
            raise ToolsError("Skill folder not found.", status_code=404)  # words: draft
        removed = self._config.skill_folders.pop(index)
        try:
            self._save()
        except Exception:
            self._config.skill_folders.insert(index, removed)
            raise
        return {"looking": True}

    async def snapshot(self, project: str | None = None) -> dict[str, Any]:
        skills, folders = await asyncio.to_thread(self._scan_skills_sync, project)
        return {
            "is_looking": False,
            "web": self.web_view(),
            "servers": [self._serialize_server(server, detail=False) for server in self._config.servers],
            "skills": skills,
            "skill_folders": folders,
        }
