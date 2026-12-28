"""The routes for agents on this Mac: listing, sign-in, accounts, custom ACP, and endpoints."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path as FilePath
from typing import Annotated, Any, Literal
from urllib.parse import quote

import httpx
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import words
from .agents import AgentCatalog, AgentInfo, AgentProblem
from .agents.adapters import ADAPTERS
from .agents.checks import EndpointProtocol, check
from .agents.endpoint_url import EndpointURLError, endpoint_api_url, validate_endpoint_url
from .agents.keychain import KeychainError, KeychainStore
from .agents.programs import Place, create_account_dir, path_marks, search_path, surroundings
from .agents.external_mcp import ExternalMcpError, ExternalMcpServer
from .agents.setup import Where
from .db import Database
from .work_events import EventWait
from .git_run import GitProblem
from .lifecycle import STARTED_BY_APP
from .local_api import require_this_mac
from .models import AGENT_ID_PATTERN, is_valid_agent_id
from .rights import MAC_ONLY, allow, caller_rights, has_rights, require_rights
from .work_steps import StepRefused

AgentId = Annotated[str, Path(pattern=AGENT_ID_PATTERN)]
Guard = Callable[..., Any]

_NO_STORE = {"Cache-Control": "no-store"}
_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_TEST_TIMEOUT_SECONDS = 10.0
_MAX_TEST_MODELS = 200
_MAX_TEST_RESPONSE_BYTES = 2 * 1024 * 1024
_HIDDEN_KEY = "(hidden: API key)"


class SignInRequest(BaseModel):
    # Where the person is: at this Mac, or with another device in the hand.
    on: Where


class CreateAccountRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=80)


class CreateAcpRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    command: str = Field(min_length=1, max_length=4096)
    args: list[str] = Field(default_factory=list, max_length=32)


class CreateEndpointRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    protocol: EndpointProtocol
    base_url: str = Field(min_length=1, max_length=2048)
    default_model: str = Field(min_length=1, max_length=200)
    extra_models: list[str] = Field(default_factory=list, max_length=50)
    api_key: str = Field(min_length=1, max_length=4096, repr=False)


class UpdateEndpointRequest(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    protocol: EndpointProtocol | None = None
    base_url: str | None = Field(default=None, max_length=2048)
    default_model: str | None = Field(default=None, max_length=200)
    extra_models: list[str] | None = Field(default=None, max_length=50)
    api_key: str | None = Field(default=None, max_length=4096, repr=False)
    clear_key: bool = False


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _error(status_code: int, detail: str, *, no_store: bool = False) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers=_NO_STORE if no_store else None,
    )


def _has_control(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _is_valid_api_key(value: str) -> bool:
    return bool(value) and value.isascii() and not _has_control(value)


def _clean_text(raw: str) -> str | None:
    cleaned = raw.strip()
    if not cleaned or _has_control(cleaned):
        return None
    return cleaned


def _clean_models(raw_models: list[str]) -> list[str] | None:
    seen: dict[str, None] = {}
    for item in raw_models:
        cleaned = item.strip()
        if not cleaned:
            continue
        if len(cleaned) > 200 or _has_control(cleaned):
            return None
        seen.setdefault(cleaned, None)
    return list(seen)


def _slug(raw: str, fallback: str, max_len: int) -> str:
    cleaned = _SLUG_RE.sub("-", raw.lower()).strip("_-")
    return cleaned[:max_len].rstrip("_-") or fallback


def _unique_id(prefix: str, raw: str, existing_ids: set[str]) -> str:
    max_slug = 64 - len(prefix) - 1
    base = f"{prefix}:{_slug(raw, prefix, max_slug)}"
    if base not in existing_ids and is_valid_agent_id(base):
        return base
    while True:
        candidate = f"{prefix}:{_slug(raw, prefix, max_slug - 7)}-{uuid.uuid4().hex[:6]}"
        if candidate not in existing_ids and is_valid_agent_id(candidate):
            return candidate


def _keychain(catalog: AgentCatalog) -> KeychainStore | None:
    return catalog._ensure_keychain()


def _secret_variants(secret: str) -> list[str]:
    quoted = quote(secret, safe="")
    variants = {
        secret,
        quoted,
        json.dumps(secret)[1:-1],
        json.dumps(secret, ensure_ascii=False)[1:-1],
    }
    if "%" in quoted:
        variants.add(quoted.lower())
    return sorted((item for item in variants if item), key=len, reverse=True)


def _replace_secret_variants(text: str, secret: str) -> str:
    scrubbed = text
    for variant in _secret_variants(secret):
        scrubbed = scrubbed.replace(variant, _HIDDEN_KEY)
    return scrubbed


def _scrub_secret(text: str, secret: str) -> str:
    # Match before and after strip_escapes so ANSI sequences inside an echoed key cannot bypass scrubbing.
    once = _replace_secret_variants(text, secret)
    stripped = _replace_secret_variants(words.strip_escapes(once), secret)
    return words.clean_error(stripped, limit=200)


def _contains_secret(text: str, secret: str) -> bool:
    return any(variant in text for variant in _secret_variants(secret))


def _error_reason_from_bytes(status_code: int, raw_body: bytes, secret: str) -> str:
    raw = ""
    try:
        body = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError):
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            raw = error["message"]
        elif isinstance(error, str):
            raw = error
        elif isinstance(body.get("message"), str):
            raw = body["message"]
        elif isinstance(body.get("detail"), str):
            raw = body["detail"]
    scrubbed = _scrub_secret(raw, secret) if raw else ""
    if scrubbed:
        return f"HTTP {status_code} ({scrubbed})"
    return f"HTTP {status_code}"


def _models_from_response(body: Any, secret: str) -> list[dict[str, str]] | None:
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return None
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in body["data"][:_MAX_TEST_MODELS]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        raw_id = item["id"].strip()
        clean_id = words.strip_escapes(raw_id)
        if (
            not clean_id
            or clean_id in seen
            or _contains_secret(raw_id, secret)
            or _contains_secret(clean_id, secret)
        ):
            continue
        raw_name = item.get("display_name") or item.get("name") or clean_id
        raw_name_str = (
            raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else clean_id
        )
        clean_name = words.strip_escapes(raw_name_str)
        if (
            not clean_name
            or _contains_secret(raw_name_str, secret)
            or _contains_secret(clean_name, secret)
        ):
            clean_name = clean_id
        seen.add(clean_id)
        models.append({"id": clean_id, "name": clean_name})
    return models


async def _read_limited(response: httpx.Response, limit: int) -> tuple[bytes, bool]:
    chunks = bytearray()
    async for chunk in response.aiter_bytes():
        remaining = limit - len(chunks)
        if len(chunk) > remaining:
            chunks.extend(chunk[:remaining])
            return bytes(chunks), True
        chunks.extend(chunk)
    return bytes(chunks), False


async def _has_running_session(agent_id: str, runner: Any, db: Database) -> bool:
    sessions = await db.list_sessions(include_archived=True, include_deleted=True)
    return any(session.agent_id == agent_id and runner.is_running(session.id) for session in sessions)


class McpUpdateRequest(BaseModel):
    enabled: bool


class ResolveMcpRequest(BaseModel):
    decision: Literal["approve", "reject"] | None = None
    answer: str | None = Field(default=None, max_length=20_000)


async def _checked_agent_id(id: str, catalog: AgentCatalog) -> str:
    if not is_valid_agent_id(id) or not await catalog.knows(id):
        raise HTTPException(status_code=422, detail="Invalid agent ID.")
    return id


def register_agent_routes(
    app: FastAPI, require_auth: Guard, require_this_mac: Guard
) -> None:
    look_guards = [Depends(require_auth), allow("look")]
    answer_guards = [Depends(require_auth), allow("answer")]
    all_guards = [Depends(require_auth), allow("all")]
    only_here = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]
    only_here_no_store = [*only_here, Depends(_no_store)]
    mutation_lock = asyncio.Lock()

    @app.get("/api/agents", dependencies=look_guards)
    async def list_agents(
        request: Request, again: bool = False, in_view: bool = False,
        installable: bool = False, for_message: str | None = None,
    ) -> dict[str, Any]:
        """The other agents on this Mac. Answers at once, and says which it still looks at.

        With `in_view`, which a screen says that has the list of agents open, it also notices by
        itself when somebody has signed in somewhere else. `again` is for a button."""
        catalog: AgentCatalog = request.app.state.agent.agents
        infos = await catalog.look(again=again, in_view=in_view)
        if for_message is not None and has_rights(caller_rights(request), "all"):
            agent = request.app.state.agent
            if for_message:
                session = await agent.db.get_session(for_message)
                if not session or session.agent_id == "phone":
                    return {"turn_workers": []}
            choices = await agent.turn_workers(for_message)
            return {"turn_workers": [row.model_dump() for row in choices]}
        if installable:
            from .agents.checks import missing

            known = {item.id for item in infos}
            infos = [*infos, *(missing(key, None) for key in ADAPTERS if key not in known)]
        return {
            "agents": [info.model_dump() for info in infos],
            "supports_management": caller_rights(request) == MAC_ONLY,
        }

    # Register literal management paths before `/api/agents/{id}/sign-in`.
    @app.post("/api/agents/accounts", dependencies=only_here, response_model=AgentInfo, status_code=201)
    async def create_account(body: CreateAccountRequest, request: Request) -> Any:
        kind = body.kind.strip().lower()
        label = _clean_text(body.label)
        if label is None:
            return _error(400, words.ACCOUNT_LABEL_REQUIRED)
        spec = ADAPTERS.get(kind)
        if spec is None or spec.account_env is None:
            return _error(400, words.ACCOUNT_UNSUPPORTED)

        db: Database = request.app.state.db
        catalog: AgentCatalog = request.app.state.agent.agents
        async with mutation_lock:
            existing = await db.list_agent_accounts()
            if any(
                row.kind == kind and row.label.casefold() == label.casefold()
                for row in existing
            ):
                return _error(409, words.ACCOUNT_DUPLICATE_ID)
            account_id = _unique_id(kind, label, {row.id for row in existing})
            try:
                account_dir = await asyncio.to_thread(create_account_dir, kind, label)
            except ValueError as exc:
                return _error(400, str(exc))
            try:
                account = await db.create_agent_account(account_id, kind, label, str(account_dir))
            except sqlite3.IntegrityError:
                await asyncio.to_thread(shutil.rmtree, account_dir, True)
                return _error(409, words.ACCOUNT_DUPLICATE_ID)
            except BaseException:
                await asyncio.to_thread(shutil.rmtree, account_dir, True)
                raise
            info = catalog.add_account(account)
            catalog.recheck(account.id)
            return JSONResponse(status_code=201, content=info.model_dump())

    @app.delete("/api/agents/accounts/{id}", dependencies=only_here)
    async def delete_account(id: AgentId, request: Request) -> Any:
        db: Database = request.app.state.db
        runner = request.app.state.agent
        catalog: AgentCatalog = runner.agents
        async with mutation_lock:
            account = await db.get_agent_account(id)
            if account is None:
                return _error(404, words.ACCOUNT_NOT_FOUND)
            if await _has_running_session(id, runner, db):
                return _error(409, words.STOP_BEFORE_REMOVE_AGENT)
            await catalog.remove_account(id)
            await db.delete_agent_account(id)
            return {"deleted": True, "env_dir": account.env_dir}

    @app.post("/api/agents/acp", dependencies=only_here, response_model=AgentInfo, status_code=201)
    async def create_acp(body: CreateAcpRequest, request: Request) -> Any:
        name = _clean_text(body.name)
        command = _clean_text(body.command)
        if name is None or command is None:
            return _error(400, words.ACP_COMMAND_REQUIRED)
        if any(len(arg) > 1024 or "\0" in arg for arg in body.args):
            return _error(400, words.ACP_INVALID_ARGS)
        if not os.path.isabs(command):
            return _error(400, words.ACP_NO_RELATIVE_COMMAND)
        if not (FilePath(command).is_file() and os.access(command, os.X_OK)):
            return _error(400, words.ACP_NOT_EXECUTABLE)

        db: Database = request.app.state.db
        catalog: AgentCatalog = request.app.state.agent.agents
        existing = await db.list_agent_acp()
        if any(row.name.casefold() == name.casefold() for row in existing):
            return _error(409, words.ACP_DUPLICATE_ID)
        probe_id = _unique_id("acp", name, {row.id for row in existing})

        # Probe outside mutation_lock while sharing the catalog's 4-probe semaphore.
        path = await search_path()
        env = surroundings(path)
        async with catalog._probe_limit:
            marks = path_marks(command)
            began = time.monotonic()
            info = await check(
                probe_id,
                Place(command),
                env,
                kind="acp",
                name=name,
                acp_args=tuple(body.args),
                version_optional=True,
            )
            took = time.monotonic() - began
        if info.state != "ready":
            return _error(409, info.detail or words.ACP_PROBE_FAILED)

        async with mutation_lock:
            existing = await db.list_agent_acp()
            if any(row.name.casefold() == name.casefold() for row in existing):
                return _error(409, words.ACP_DUPLICATE_ID)
            existing_ids = {row.id for row in existing}
            acp_id = probe_id if probe_id not in existing_ids else _unique_id("acp", name, existing_ids)
            if acp_id != info.id:
                info = info.model_copy(update={"id": acp_id})
            try:
                acp = await db.create_agent_acp(acp_id, name, command, list(body.args))
            except sqlite3.IntegrityError:
                return _error(409, words.ACP_DUPLICATE_ID)
            catalog.add_acp(acp)
            known = catalog._known.get(acp.id)
            if known is not None:
                known.info = info
                known.place = Place(command)
                known.marks = marks
                known.checked_at = time.monotonic()
                known.took = took
            return JSONResponse(status_code=201, content=info.model_dump())

    @app.delete("/api/agents/acp/{id}", dependencies=only_here)
    async def delete_acp(id: AgentId, request: Request) -> Any:
        db: Database = request.app.state.db
        runner = request.app.state.agent
        catalog: AgentCatalog = runner.agents
        async with mutation_lock:
            acp = await db.get_agent_acp(id)
            if acp is None:
                return _error(404, words.ACP_NOT_FOUND)
            if await _has_running_session(id, runner, db):
                return _error(409, words.STOP_BEFORE_REMOVE_AGENT)
            await catalog.remove_acp(id)
            await db.delete_agent_acp(id)
            return {"deleted": True}

    @app.post(
        "/api/agents/endpoints",
        dependencies=only_here_no_store,
        response_model=AgentInfo,
        status_code=201,
    )
    async def create_endpoint(body: CreateEndpointRequest, request: Request) -> Any:
        name = _clean_text(body.name)
        default_model = _clean_text(body.default_model)
        extra_models = _clean_models(body.extra_models)
        if name is None or default_model is None:
            return _error(400, words.ENDPOINT_NAME_REQUIRED, no_store=True)
        if extra_models is None:
            return _error(400, words.ENDPOINT_INVALID_EXTRA_MODELS, no_store=True)
        api_key = body.api_key.strip()
        if not api_key:
            return _error(400, words.ENDPOINT_KEY_REQUIRED, no_store=True)
        if not _is_valid_api_key(api_key):
            return _error(400, words.ENDPOINT_KEY_INVALID, no_store=True)
        try:
            base_url = validate_endpoint_url(body.base_url)
        except EndpointURLError as exc:
            return _error(400, str(exc), no_store=True)

        db: Database = request.app.state.db
        catalog: AgentCatalog = request.app.state.agent.agents
        async with mutation_lock:
            existing = await db.list_agent_endpoints()
            if any(row.name.casefold() == name.casefold() for row in existing):
                return _error(409, words.ENDPOINT_DUPLICATE_ID, no_store=True)
            endpoint_id = _unique_id("api", name, {row.id for row in existing})
            keychain_ref = f"endpoint:{uuid.uuid4().hex}"
            store = _keychain(catalog)
            if store is None:
                return _error(409, words.KEYCHAIN_UNAVAILABLE, no_store=True)
            try:
                await asyncio.to_thread(store.set, keychain_ref, api_key)
            except ValueError:
                return _error(400, words.ENDPOINT_KEY_INVALID, no_store=True)
            except KeychainError as exc:
                return _error(409, str(exc), no_store=True)
            try:
                endpoint = await db.create_agent_endpoint(
                    endpoint_id,
                    name,
                    body.protocol,
                    base_url,
                    default_model,
                    extra_models,
                    keychain_ref,
                )
            except sqlite3.IntegrityError:
                with suppress(KeychainError, ValueError):
                    await asyncio.to_thread(store.delete, keychain_ref)
                return _error(409, words.ENDPOINT_DUPLICATE_ID, no_store=True)
            except BaseException:
                with suppress(KeychainError, ValueError):
                    await asyncio.to_thread(store.delete, keychain_ref)
                raise
            info = catalog.upsert_endpoint(endpoint, has_key=True)
            return JSONResponse(status_code=201, content=info.model_dump(), headers=_NO_STORE)

    @app.patch(
        "/api/agents/endpoints/{id}",
        dependencies=only_here_no_store,
        response_model=AgentInfo,
    )
    async def update_endpoint(id: AgentId, body: UpdateEndpointRequest, request: Request) -> Any:
        if body.clear_key and body.api_key is not None:
            return _error(400, words.ENDPOINT_KEY_CONFLICT, no_store=True)
        new_key: str | None = None
        if body.api_key is not None:
            stripped = body.api_key.strip()
            if not stripped:
                return _error(400, words.ENDPOINT_EMPTY_KEY, no_store=True)
            if not _is_valid_api_key(stripped):
                return _error(400, words.ENDPOINT_KEY_INVALID, no_store=True)
            new_key = stripped

        updates: dict[str, Any] = {}
        if body.name is not None:
            name = _clean_text(body.name)
            if name is None:
                return _error(400, words.ENDPOINT_NAME_REQUIRED, no_store=True)
            updates["name"] = name
        if body.protocol is not None:
            updates["protocol"] = body.protocol
        if body.base_url is not None:
            try:
                updates["base_url"] = validate_endpoint_url(body.base_url)
            except EndpointURLError as exc:
                return _error(400, str(exc), no_store=True)
        if body.default_model is not None:
            default_model = _clean_text(body.default_model)
            if default_model is None:
                return _error(400, words.ENDPOINT_NAME_REQUIRED, no_store=True)
            updates["default_model"] = default_model
        if body.extra_models is not None:
            extra_models = _clean_models(body.extra_models)
            if extra_models is None:
                return _error(400, words.ENDPOINT_INVALID_EXTRA_MODELS, no_store=True)
            updates["extra_models"] = extra_models

        db: Database = request.app.state.db
        catalog: AgentCatalog = request.app.state.agent.agents
        async with mutation_lock:
            existing = await db.get_agent_endpoint(id)
            if existing is None:
                return _error(404, words.ENDPOINT_NOT_FOUND, no_store=True)
            if "name" in updates:
                others = await db.list_agent_endpoints()
                if any(
                    row.id != id and row.name.casefold() == updates["name"].casefold()
                    for row in others
                ):
                    return _error(409, words.ENDPOINT_DUPLICATE_ID, no_store=True)

            store: KeychainStore | None = None
            if body.clear_key or new_key is not None:
                store = _keychain(catalog)
                if store is None:
                    return _error(409, words.KEYCHAIN_UNAVAILABLE, no_store=True)

            if updates:
                updated = await db.update_agent_endpoint(id, **updates)
                if updated is None:
                    return _error(404, words.ENDPOINT_NOT_FOUND, no_store=True)
            else:
                updated = existing

            async def _rollback_db() -> None:
                if not updates:
                    return
                rolled_back = False
                try:
                    restored = await db.update_agent_endpoint(
                        id,
                        name=existing.name,
                        protocol=existing.protocol,
                        base_url=existing.base_url,
                        default_model=existing.default_model,
                        extra_models=existing.extra_models,
                    )
                    rolled_back = restored is not None
                except Exception:
                    rolled_back = False
                if not rolled_back:
                    has_key_now = await asyncio.to_thread(
                        catalog._has_endpoint_key, updated.keychain_ref
                    )
                    catalog.upsert_endpoint(updated, has_key=has_key_now)

            if new_key is not None and store is not None:
                key_error: tuple[int, str] | None = None
                try:
                    await asyncio.to_thread(store.set, existing.keychain_ref, new_key)
                except ValueError:
                    key_error = (400, words.ENDPOINT_KEY_INVALID)
                except KeychainError as exc:
                    key_error = (409, str(exc))
                if key_error is not None:
                    await _rollback_db()
                    return _error(key_error[0], key_error[1], no_store=True)
                has_key = True
            elif body.clear_key and store is not None:
                delete_error: str | None = None
                try:
                    await asyncio.to_thread(store.delete, existing.keychain_ref)
                except KeychainError as exc:
                    delete_error = str(exc)
                if delete_error is not None:
                    await _rollback_db()
                    return _error(409, delete_error, no_store=True)
                has_key = False
            else:
                has_key = await asyncio.to_thread(catalog._has_endpoint_key, updated.keychain_ref)

            info = catalog.upsert_endpoint(updated, has_key=has_key)
            return JSONResponse(status_code=200, content=info.model_dump(), headers=_NO_STORE)

    @app.delete("/api/agents/endpoints/{id}", dependencies=only_here)
    async def delete_endpoint(id: AgentId, request: Request) -> Any:
        db: Database = request.app.state.db
        runner = request.app.state.agent
        catalog: AgentCatalog = runner.agents
        async with mutation_lock:
            endpoint = await db.get_agent_endpoint(id)
            if endpoint is None:
                return _error(404, words.ENDPOINT_NOT_FOUND)
            if await _has_running_session(id, runner, db):
                return _error(409, words.STOP_BEFORE_REMOVE_AGENT)
            store = _keychain(catalog)
            if store is None:
                return _error(409, words.KEYCHAIN_UNAVAILABLE)
            try:
                await asyncio.to_thread(store.delete, endpoint.keychain_ref)
            except KeychainError as exc:
                return _error(409, str(exc))
            await catalog.remove_endpoint(id)
            await db.delete_agent_endpoint(id)
            return {"deleted": True}

    @app.post("/api/agents/endpoints/{id}/test", dependencies=only_here_no_store)
    async def test_endpoint(id: AgentId, request: Request) -> Any:
        db: Database = request.app.state.db
        catalog: AgentCatalog = request.app.state.agent.agents
        endpoint = await db.get_agent_endpoint(id)
        if endpoint is None:
            return _error(404, words.ENDPOINT_NOT_FOUND, no_store=True)
        try:
            models_url = endpoint_api_url(endpoint.base_url, "/v1/models")
        except EndpointURLError as exc:
            return JSONResponse(
                content={"ok": False, "detail": words.endpoint_test_failed(str(exc).rstrip("."))},
                headers=_NO_STORE,
            )

        store = _keychain(catalog)
        if store is None:
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.KEYCHAIN_UNAVAILABLE.rstrip(".")),
                },
                headers=_NO_STORE,
            )
        try:
            api_key = await asyncio.to_thread(store.get, endpoint.keychain_ref)
        except (KeychainError, ValueError):
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.KEYCHAIN_UNAVAILABLE.rstrip(".")),
                },
                headers=_NO_STORE,
            )
        if not api_key:
            return JSONResponse(
                content={"ok": False, "detail": words.ENDPOINT_MISSING_KEY},
                headers=_NO_STORE,
            )
        if not _is_valid_api_key(api_key):
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.ENDPOINT_KEY_INVALID.rstrip(".")),
                },
                headers=_NO_STORE,
            )

        if endpoint.protocol == "anthropic":
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Accept": "application/json",
            }
        else:
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            }

        encode_failed = False
        timed_out = False
        http_failed = False
        is_redirect = False
        status_code = 0
        raw_body = b""
        too_large = False
        try:
            async with httpx.AsyncClient(
                follow_redirects=False,
                timeout=_TEST_TIMEOUT_SECONDS,
                trust_env=False,
            ) as client:
                async with client.stream("GET", models_url, headers=headers) as response:
                    status_code = response.status_code
                    is_redirect = response.is_redirect
                    if not is_redirect:
                        raw_body, too_large = await _read_limited(
                            response, _MAX_TEST_RESPONSE_BYTES
                        )
        except UnicodeEncodeError:
            encode_failed = True
        except (httpx.TimeoutException, TimeoutError):
            timed_out = True
        except httpx.HTTPError:
            http_failed = True

        # Return outside except so UnicodeEncodeError.object never leaks through __context__.
        if encode_failed:
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.ENDPOINT_KEY_INVALID.rstrip(".")),
                },
                headers=_NO_STORE,
            )
        if timed_out:
            return JSONResponse(
                content={"ok": False, "detail": words.endpoint_test_failed(words.ENDPOINT_TIMEOUT)},
                headers=_NO_STORE,
            )
        if http_failed:
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.ENDPOINT_UNREACHABLE),
                },
                headers=_NO_STORE,
            )
        if is_redirect:
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.ENDPOINT_REDIRECT_REFUSED),
                },
                headers=_NO_STORE,
            )
        if status_code >= 400:
            reason = _error_reason_from_bytes(status_code, raw_body, api_key)
            return JSONResponse(
                content={"ok": False, "detail": words.endpoint_test_failed(reason)},
                headers=_NO_STORE,
            )
        if too_large:
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.ENDPOINT_BAD_RESPONSE),
                },
                headers=_NO_STORE,
            )
        try:
            body = json.loads(raw_body)
        except (ValueError, UnicodeDecodeError):
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.ENDPOINT_BAD_RESPONSE),
                },
                headers=_NO_STORE,
            )
        models = _models_from_response(body, api_key)
        if models is None:
            return JSONResponse(
                content={
                    "ok": False,
                    "detail": words.endpoint_test_failed(words.ENDPOINT_BAD_RESPONSE),
                },
                headers=_NO_STORE,
            )
        return JSONResponse(
            content={"ok": True, "models": models, "detail": None},
            headers=_NO_STORE,
        )

    @app.get("/api/agents/events", dependencies=only_here_no_store)
    async def wait_events(request: Request, query: Annotated[EventWait, Query()]) -> dict[str, Any]:
        # A terminal that closes its pipe should leave no long wait behind.
        task = asyncio.create_task(request.app.state.work.feed.wait(query))

        async def disconnected() -> None:
            while (await request.receive())["type"] != "http.disconnect":
                pass

        gone = asyncio.create_task(disconnected())
        try:
            await asyncio.wait((task, gone), return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                return task.result()
            raise HTTPException(status_code=499)
        finally:
            gone.cancel()
            task.cancel()
            await asyncio.gather(gone, task, return_exceptions=True)

    @app.get("/api/agents/mcp", dependencies=look_guards)
    async def get_mcp(request: Request) -> dict[str, Any]:
        mcp: ExternalMcpServer = request.app.state.work.external_mcp
        return mcp.status()

    @app.patch("/api/agents/mcp", dependencies=only_here)
    async def update_mcp(
        body: McpUpdateRequest, request: Request, response: Response
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        mcp: ExternalMcpServer = request.app.state.work.external_mcp
        mcp.set_started_by_app(getattr(request.app.state, "started_by", None) == STARTED_BY_APP)
        return await mcp.set_enabled(body.enabled)

    @app.post("/api/agents/mcp/rotate", dependencies=only_here)
    async def rotate_mcp(request: Request, response: Response) -> dict[str, bool]:
        response.headers["Cache-Control"] = "no-store"
        mcp: ExternalMcpServer = request.app.state.work.external_mcp
        mcp.set_started_by_app(getattr(request.app.state, "started_by", None) == STARTED_BY_APP)
        await mcp.rotate_token()
        return {"rotated": True}

    @app.post("/api/agents/mcp/requests/{id}", dependencies=answer_guards)
    async def resolve_mcp_request(
        id: Annotated[str, Path(min_length=1, max_length=100)],
        body: ResolveMcpRequest,
        request: Request,
    ) -> dict[str, Any]:
        if body.decision == "approve":
            row = await request.app.state.db.get_external_mcp_request(id)
            if row is not None and row.get("kind") == "bring_in":
                require_rights(request, "all")
        mcp: ExternalMcpServer = request.app.state.work.external_mcp

        async def start_land(session_id: str, message: str | None) -> None:
            try:
                approved = getattr(request.state, "confirmed", {}).get(session_id)
                await request.app.state.steps.land_external(session_id, message, confirmed=approved)
            except StepRefused as exc:
                raise GitProblem(str(exc)) from exc

        try:
            return await mcp.resolve_request(
                id,
                decision=body.decision,
                answer=body.answer,
                start_land=start_land,
            )
        except ExternalMcpError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc

    @app.post("/api/agents/{id}/sign-in", dependencies=all_guards, response_model=AgentInfo)
    async def sign_in(id: AgentId, body: SignInRequest, request: Request) -> Any:
        """Starts the maker's own way to sign in, and answers once there is a page or a code."""
        catalog: AgentCatalog = request.app.state.agent.agents
        try:
            return await catalog.sign_in(await _checked_agent_id(id, catalog), body.on)
        except FileNotFoundError as exc:
            raise HTTPException(503, words.AGENT_NOT_AVAILABLE) from exc
        except AgentProblem as exc:
            return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.delete("/api/agents/{id}/sign-in", dependencies=all_guards, response_model=AgentInfo)
    async def stop_signing_in(id: AgentId, request: Request) -> Any:
        """Also takes away what is said about one that did not work out."""
        catalog: AgentCatalog = request.app.state.agent.agents
        try:
            return await catalog.stop_signing_in(await _checked_agent_id(id, catalog))
        except AgentProblem as exc:
            return JSONResponse(status_code=409, content={"detail": str(exc)})
