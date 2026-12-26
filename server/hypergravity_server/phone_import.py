"""Idempotent import of standalone iPhone sessions onto the Mac helper."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import words
from .config import get_config_path
from .db import Database, utc_now
from .files.hiding import (
    _HAS_A_PASSWORD,
    _INLINE_ASSIGN,
    _QUERY_PARAM,
    _is_worth_it,
    without_secrets,
)
from .models import NEW_SESSION_TITLE
from .rights import allow

_MAX_SESSIONS_PER_IMPORT = 100
_MAX_MESSAGES_PER_SESSION = 500
_MAX_ID_LEN = 128
_MAX_TITLE_LEN = 500
_MAX_LABEL_LEN = 200
_MAX_CONTENT_LEN = 200_000
_PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r"(?:[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|[\s\S]*)"
)
_COLON_ASSIGN = re.compile(
    r"([\w.-]+)[ \t]*:[ \t]*(?!//)([^\s\"'`,;<>()=“”‘’\[\]{}=]{6,}=*)",
    re.ASCII,
)


def _has_control(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


def _clean_id(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or _has_control(cleaned):
        raise ValueError("Identifier must not be empty or contain control characters.")
    return cleaned


def _parse_utc(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if "T" not in cleaned and "t" not in cleaned:
        raise ValueError("Timestamp must be ISO-8601 UTC.")
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        raise ValueError("Timestamp must be ISO-8601 UTC.") from None
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include a timezone.")
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scrub_secrets(text: str) -> str:
    """Scrub private-key blocks, URL secrets, spaced/colon assignments, and standard secret shapes."""

    def replace_group(
        found: re.Match[str], group: int, name: str, *, strip_punct: bool = False
    ) -> str:
        raw = found[group]
        cleaned = raw.rstrip("\"'`<>(),;.") if strip_punct else raw
        if not _is_worth_it(name, cleaned):
            return found[0]
        start = found.start(group) - found.start(0)
        end = start + len(cleaned)
        return found[0][:start] + "..." + found[0][end:]

    def instead_url_secret(found: re.Match[str]) -> str:
        group = 1 if found[1] is not None else 2
        return replace_group(found, group, "PASSWORD", strip_punct=True)

    def instead_param(found: re.Match[str]) -> str:
        return replace_group(found, 2, found[1], strip_punct=True)

    def instead_named(found: re.Match[str]) -> str:
        return replace_group(found, 2, found[1])

    text = _PRIVATE_KEY_BLOCK.sub("...", text)
    text = _HAS_A_PASSWORD.sub(instead_url_secret, text)
    text = _QUERY_PARAM.sub(instead_param, text)
    text = _INLINE_ASSIGN.sub(instead_named, text)
    text = _COLON_ASSIGN.sub(instead_named, text)
    return without_secrets(text)


def _clean_line(raw: str) -> str:
    # Scrub before stripping escapes to keep multiline key blocks intact, and again after for split tokens.
    return " ".join(_scrub_secrets(words.strip_escapes(_scrub_secrets(raw))).split())


def phone_sessions_dir() -> Path:
    """Dedicated empty folder for imported iPhone sessions, created once."""
    folder = get_config_path().parent / "phone-sessions"
    folder.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        os.chmod(folder, 0o700)
    return folder


class ImportPhoneMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str = Field(min_length=1, max_length=_MAX_ID_LEN)
    role: Literal["user", "assistant"]
    content: str = Field(default="", max_length=_MAX_CONTENT_LEN)
    created_at: str | None = Field(default=None, max_length=64)

    @field_validator("client_message_id")
    @classmethod
    def _valid_message_id(cls, value: str) -> str:
        return _clean_id(value)

    @field_validator("created_at")
    @classmethod
    def _valid_created_at(cls, value: str | None) -> str | None:
        return _parse_utc(value)


class ImportPhoneSession(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_session_id: str = Field(min_length=1, max_length=_MAX_ID_LEN)
    title: str = Field(default=NEW_SESSION_TITLE, max_length=_MAX_TITLE_LEN)
    model_id: str = Field(min_length=1, max_length=_MAX_ID_LEN)
    model_label: str | None = Field(default=None, max_length=_MAX_LABEL_LEN)
    created_at: str | None = Field(default=None, max_length=64)
    updated_at: str | None = Field(default=None, max_length=64)
    messages: list[ImportPhoneMessage] = Field(
        default_factory=list, max_length=_MAX_MESSAGES_PER_SESSION
    )

    @field_validator("client_session_id", "model_id")
    @classmethod
    def _valid_ids(cls, value: str) -> str:
        return _clean_id(value)

    @field_validator("created_at", "updated_at")
    @classmethod
    def _valid_timestamps(cls, value: str | None) -> str | None:
        return _parse_utc(value)


class ImportPhoneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sessions: list[ImportPhoneSession] = Field(max_length=_MAX_SESSIONS_PER_IMPORT)


class ImportPhoneResult(BaseModel):
    client_session_id: str
    session_id: str | None = None
    status: Literal["created", "updated", "existing", "deleted", "conflict"]
    messages_added: int = 0


class ImportPhoneResponse(BaseModel):
    imported: list[ImportPhoneResult]


async def _require_paired_phone(request: Request) -> None:
    phone_id = request.scope.get("phone")
    if not isinstance(phone_id, str) or not phone_id:
        raise HTTPException(status_code=403, detail=words.PHONE_IMPORT_ONLY)
    devices = getattr(request.app.state, "devices", None)
    if devices is not None:
        info = devices.describe(phone_id)
        if info is not None and info.get("kind") != "phone":
            raise HTTPException(status_code=403, detail=words.PHONE_IMPORT_ONLY)


def register_phone_import_routes(app: FastAPI, require_auth: Callable[..., Any]) -> None:
    guards = [Depends(require_auth), allow("all"), Depends(_require_paired_phone)]

    @app.post(
        "/api/sessions/import-phone",
        dependencies=guards,
        response_model=ImportPhoneResponse,
    )
    async def import_phone_sessions(
        body: ImportPhoneRequest,
        request: Request,
    ) -> ImportPhoneResponse:
        if not body.sessions:
            return ImportPhoneResponse(imported=[])

        phone_id = str(request.scope["phone"])
        database: Database = request.app.state.db
        steps = getattr(request.app.state, "steps", None)
        agent = getattr(request.app.state, "agent", None)
        work = getattr(request.app.state, "work", None)
        workspace = str(phone_sessions_dir().resolve())
        now = utc_now()
        results: list[ImportPhoneResult] = []

        for item in body.sessions:
            title = _clean_line(item.title) or NEW_SESSION_TITLE
            model_label = (
                (_clean_line(item.model_label) or None)
                if item.model_label is not None
                else None
            )
            created_at = item.created_at or now
            updated_at = item.updated_at or created_at
            messages = [
                (
                    msg.client_message_id,
                    msg.role,
                    _scrub_secrets(msg.content),
                    msg.created_at or created_at,
                )
                for msg in item.messages
            ]
            existing = await database.find_imported_phone_session(phone_id, item.client_session_id)
            if steps is not None and existing is not None:
                async with steps.lock_for(existing[0]):
                    session_id, status, added, created_messages = await database.import_phone_session(
                        phone_id=phone_id,
                        client_session_id=item.client_session_id,
                        title=title,
                        workspace_path=workspace,
                        model_id=item.model_id,
                        model_label=model_label,
                        created_at=created_at,
                        updated_at=updated_at,
                        messages=messages,
                    )
            else:
                session_id, status, added, created_messages = await database.import_phone_session(
                    phone_id=phone_id,
                    client_session_id=item.client_session_id,
                    title=title,
                    workspace_path=workspace,
                    model_id=item.model_id,
                    model_label=model_label,
                    created_at=created_at,
                    updated_at=updated_at,
                    messages=messages,
                )
            if status == "updated" and session_id is not None:
                if agent is not None:
                    for msg in created_messages:
                        await agent.broadcaster.broadcast(
                            session_id, {"type": "message_created", "message": msg.model_dump()}
                        )
                if work is not None:
                    work.tell(session_id)
            results.append(
                ImportPhoneResult(
                    client_session_id=item.client_session_id,
                    session_id=session_id,
                    status=status,
                    messages_added=added,
                )
            )

        return ImportPhoneResponse(imported=results)
