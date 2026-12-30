"""HTTP routes for declarative rules, previews, suggestions, holds, and webhook secrets."""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import secrets
import sqlite3
import weakref
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import aiosqlite
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StrictBool

from . import platform, words
from .clients import is_this_mac
from .config import ServerConfig
from .db import utc_now
from .files import spots
from .files.hiding import Values, has_secret, without_secrets
from .files.net import combine_values, get_global_values
from .files.spots import Refused
from .rights import allow, require_rights
from .rules_file import (
    DEFAULT_MAX_CONSECUTIVE_FAILURES,
    DEFAULT_MAX_MINUTES,
    DEFAULT_MAX_RUNS_PER_DAY,
    DEFAULT_MAX_TOKENS,
    MAX_FILE_BYTES,
    MAX_SENTENCE_LEN,
    RuleFileError,
    RuleSecretError,
    RuleSpec,
    RuleStep,
    format_rule_toml,
    is_valid_slug,
    parse_rule_toml,
    rule_from_dict,
    rule_hash,
    rule_rel_path,
)
from .rules_runner import RuleRunnerError, RulesRunner
from .rules_schedule import (
    RuleScheduleError,
    format_utc,
    next_scheduled_slot,
    parse_sentence,
)
from .rules_store import (
    MAX_INSTRUCTION_BYTES,
    RulesStore,
    RuleFileConflictError,
    RuleKeyUnavailableError,
    _read_regular_no_symlink,
    _scrub_text as _store_scrub_text,
    append_instruction_line,
    delete_rule_toml,
    read_rule_toml,
    resolve_instruction_target,
    write_rule_toml,
)
from .rules_triggers import RulesTriggers
from .work import order_of
from .work_agreed import _fresh_values

Guard = Callable[..., Awaitable[None]]

DEFAULT_SNOOZE_DAYS = 14
MAX_REASON_LEN = 500
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MODE_RANK: dict[str, int] = {"ask": 0, "plan": 1, "agent": 2}
_AUTHOR_RANK: dict[str, int] = {"self": 0, "collaborator": 1, "any": 2}
_OUTER_RUN_META_KEYS: frozenset[str] = frozenset(
    {
        "run_id",
        "owner_kind",
        "owner_id",
        "rule_id",
        "trigger_kind",
        "slot_key",
        "state",
        "has_result",
        "session_id",
        "started_at",
        "ended_at",
        "updated_at",
    }
)
_OUTER_STEP_META_KEYS: frozenset[str] = frozenset(
    {
        "step_run_id",
        "run_id",
        "owner_kind",
        "owner_id",
        "step_id",
        "idempotency_key",
        "kind",
        "effect",
        "state",
        "payload_sha256",
        "started_at",
        "ended_at",
    }
)
_OUTER_DECISION_META_KEYS: frozenset[str] = frozenset(
    {
        "kind",
        "rule_id",
        "step_run_id",
        "run_id",
        "session_id",
        "payload_sha256",
        "effect",
        "why",
        "question_id",
        "updated_at",
    }
)
_ATTENTION_PAUSED_REASONS: frozenset[str] = frozenset(
    {"failed_three_times", "file_changed", "disk_low", "gh_missing", "gh_signed_out"}
)
_SUGGESTION_LOCKS: weakref.WeakKeyDictionary[RulesStore, dict[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)


class PauseAllRequest(BaseModel):
    paused: StrictBool


class PreviewRuleRequest(BaseModel):
    sentence: str = Field(min_length=1, max_length=MAX_SENTENCE_LEN)
    project_path: str | None = Field(default=None, max_length=4096)
    zone: str = Field(default="UTC", min_length=1, max_length=128)


class CreateSuggestionRequest(BaseModel):
    source: Literal["correction", "agent"]
    project_path: str = Field(min_length=1, max_length=4096)
    target: Literal["agents_md", "claude_md", "rule"]
    sentence: str = Field(min_length=1, max_length=MAX_SENTENCE_LEN)
    draft_content: str = Field(default="", max_length=MAX_FILE_BYTES)
    fingerprint: str | None = Field(default=None, max_length=256)
    evidence: dict[str, Any] | list[Any] = Field(default_factory=dict)


class AcceptSuggestionRequest(BaseModel):
    confirm: StrictBool
    expected_hash: str | None = Field(default=None, max_length=128)
    sentence: str | None = Field(default=None, max_length=MAX_SENTENCE_LEN)
    enable: StrictBool = False
    spec: dict[str, Any] | None = None


class SnoozeSuggestionRequest(BaseModel):
    days: int = Field(default=DEFAULT_SNOOZE_DAYS, ge=1, le=365)


class NeverSuggestionRequest(BaseModel):
    reason: str = Field(default="never", max_length=128)


class CreateRuleRequest(BaseModel):
    project_path: str = Field(min_length=1, max_length=4096)
    spec: dict[str, Any]
    confirm: StrictBool
    enabled: StrictBool = False


class PatchRuleRequest(BaseModel):
    spec: dict[str, Any]
    expected_hash: str = Field(min_length=1, max_length=128)
    confirm: StrictBool


class DeleteRuleRequest(BaseModel):
    confirm: StrictBool
    remove_file: StrictBool = False


class EnableRuleRequest(BaseModel):
    enabled: StrictBool
    expected_hash: str | None = Field(default=None, max_length=128)


class RunRuleRequest(BaseModel):
    confirm: StrictBool


class DecideRuleStepRequest(BaseModel):
    decision: Literal["allow", "deny", "mark_done", "cancel"]
    payload_sha256: str = Field(min_length=1, max_length=128)
    answer: str | None = Field(default=None, max_length=4000)


# ------------------------------------------------------------------ auth & scoping helpers


def _is_remote(request: Request) -> bool:
    return "phone" in request.scope or not is_this_mac(
        request.client.host if request.client else None
    )


async def _known_projects(request: Request) -> set[str]:
    state = request.app.state
    return {
        os.path.realpath(state.work.project_of(session))
        for session in await state.db.list_sessions()
    }


async def _ensure_project_allowed(request: Request, raw_path: str) -> str:
    candidate = Path(raw_path).expanduser()
    if _is_remote(request):
        if not candidate.is_absolute():
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        canonical = os.path.realpath(str(candidate))
        if canonical not in await _known_projects(request):
            raise HTTPException(status_code=403, detail=words.NO_KNOWN_PROJECT)
        return canonical
    return os.path.realpath(str(candidate))


async def _ensure_existing_project_allowed(request: Request, raw_path: str) -> str:
    canonical = await _ensure_project_allowed(request, raw_path)
    if not Path(canonical).is_dir():
        raise HTTPException(status_code=404, detail=words.NO_SUCH_FOLDER)
    return canonical


# ------------------------------------------------------------------ scrubbing & secret checks


async def _project_values(project_path: str | None) -> Values | None:
    if not project_path or not os.path.isdir(project_path):
        return get_global_values()
    fresh: Values | None = None
    with suppress(Exception):
        fresh = await _fresh_values((project_path,))
    return combine_values(fresh, get_global_values())


def _normalize_quotes(text: str) -> str:
    return text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')


def _contains_secret(text: str, values: Values | None) -> bool:
    if not text:
        return False
    if has_secret(text) or has_secret(_normalize_quotes(text)):
        return True
    if values is not None and values.out_of(text) != text:
        return True
    return False


def _spec_contains_project_secret(data: Mapping[str, Any], values: Values | None) -> bool:
    if values is None:
        return False

    def _walk(node: Any, key: str = "") -> bool:
        if isinstance(node, str):
            if key in ("schema", "kind", "effect", "action", "when", "mode", "session"):
                return False
            return values.out_of(node) != node
        if isinstance(node, Mapping):
            return any(_walk(v, str(k)) for k, v in node.items())
        if isinstance(node, (list, tuple)):
            return any(_walk(item, key) for item in node)
        return False

    return _walk(data)


def _scrub_text(text: str | None, values: Values | None) -> str | None:
    if text is None:
        return None
    cleaned = values.out_of(text) if values is not None else text
    return without_secrets(cleaned)


def _scrub_json_text(raw: str, values: Values | None) -> str:
    return _scrub_text(raw, values) or ""


def _scrub_json_value(value: Any, values: Values | None) -> Any:
    try:
        serialized = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return _scrub_obj(value, values)
    cleaned = _scrub_json_text(serialized, values)
    try:
        return json.loads(cleaned)
    except ValueError:
        return cleaned


def _scrub_obj(
    value: Any,
    values: Values | None,
    *,
    skip_keys: frozenset[str] = frozenset(),
    json_keys: frozenset[str] = frozenset(),
    _outer: bool = True,
) -> Any:
    if isinstance(value, str):
        return _scrub_text(value, values)
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in value.items():
            raw_key = str(k)
            if _outer and raw_key in skip_keys:
                out[raw_key] = v
            elif _outer and raw_key in json_keys and isinstance(v, str):
                out[raw_key] = _scrub_json_text(v, values)
            else:
                clean_key = _scrub_text(raw_key, values) or ""
                out[clean_key] = _scrub_obj(v, values, _outer=False)
        return out
    if isinstance(value, list):
        return [_scrub_obj(item, values, _outer=False) for item in value]
    return value


def _parse_json_any(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _is_snooze_active(snooze_until: str | None, now: datetime) -> bool:
    at = _parse_iso_utc(snooze_until)
    return at is not None and at > now


# ------------------------------------------------------------------ rule policy helpers


def _requires_mac_for_new_spec(spec: RuleSpec) -> str | None:
    if spec.when.kind == "webhook":
        return words.RULE_MAC_ONLY_HOOK
    if (
        spec.may_do.commands
        or spec.may_do.paths
        or spec.where.project_rel != "."
        or any(step.kind == "command" for step in spec.steps)
        or spec.stop.max_minutes > DEFAULT_MAX_MINUTES
        or spec.stop.max_tokens > DEFAULT_MAX_TOKENS
        or spec.stop.max_runs_per_day > DEFAULT_MAX_RUNS_PER_DAY
        or spec.stop.max_consecutive_failures > DEFAULT_MAX_CONSECUTIVE_FAILURES
    ):
        return words.MAC_ONLY
    return None


def _patch_requires_mac(old: RuleSpec, new: RuleSpec) -> str | None:
    if new.when.kind == "webhook" and old.when.kind != "webhook":
        return words.RULE_MAC_ONLY_HOOK
    if (
        new.may_do.commands != old.may_do.commands
        or new.may_do.paths != old.may_do.paths
        or new.where.project_rel != old.where.project_rel
        or new.stop.max_minutes > old.stop.max_minutes
        or new.stop.max_tokens > old.stop.max_tokens
        or new.stop.max_runs_per_day > old.stop.max_runs_per_day
        or new.stop.max_consecutive_failures > old.stop.max_consecutive_failures
    ):
        return words.MAC_ONLY
    old_cmds = {s.id: s.command for s in old.steps if s.kind == "command"}
    new_cmds = {s.id: s.command for s in new.steps if s.kind == "command"}
    if new_cmds != old_cmds:
        return words.MAC_ONLY
    return None


def _step_widened(old: RuleStep, new: RuleStep) -> bool:
    effect_rank = {"read_only": 0, "local_copy": 1, "external_once": 2}
    if new.kind != old.kind or new.action != old.action:
        return True
    if effect_rank.get(new.effect, 9) > effect_rank.get(old.effect, 9):
        return True
    if new.prompt != old.prompt or new.command != old.command:
        return True
    if new.question != old.question or new.options != old.options:
        return True
    if new.when != old.when:
        return True
    if new.retries > old.retries or new.timeout_seconds > old.timeout_seconds:
        return True
    if new.retry_from_checkpoint and not old.retry_from_checkpoint:
        return True
    return False


def _is_widening(old: RuleSpec, new: RuleSpec) -> bool:
    """Return True when `new` expands rights, scope, triggers, steps, or budgets over `old`."""
    if _MODE_RANK.get(new.may_do.mode, 9) > _MODE_RANK.get(old.may_do.mode, 9):
        return True
    if not set(new.may_do.commands).issubset(set(old.may_do.commands)):
        return True
    if not set(new.may_do.paths).issubset(set(old.may_do.paths)):
        return True
    if new.where.project_rel != old.where.project_rel:
        return True
    if old.where.copy and not new.where.copy:
        return True
    if new.where.session != old.where.session and new.where.session == "same":
        return True
    if new.who.agent != old.who.agent:
        return True
    if (
        new.stop.max_minutes > old.stop.max_minutes
        or new.stop.max_tokens > old.stop.max_tokens
        or new.stop.max_runs_per_day > old.stop.max_runs_per_day
        or new.stop.max_consecutive_failures > old.stop.max_consecutive_failures
    ):
        return True

    old_when, new_when = old.when, new.when
    if new_when.kind != old_when.kind:
        return True
    if new_when.kind == "local":
        if new_when.event != old_when.event or new_when.branch != old_when.branch or new_when.agent != old_when.agent:
            return True
    elif new_when.kind == "github":
        if new_when.event != old_when.event or new_when.branch != old_when.branch:
            return True
        if new_when.interval_seconds < old_when.interval_seconds:
            return True
        if _AUTHOR_RANK.get(new_when.author_filter, 9) > _AUTHOR_RANK.get(old_when.author_filter, 9):
            return True
        if not set(old_when.labels).issubset(set(new_when.labels)):
            return True
    elif new_when.kind == "webhook":
        if new_when.scheme != old_when.scheme:
            return True
        if new_when.accept_queued and not old_when.accept_queued:
            return True
        if not set(old_when.filters).issubset(set(new_when.filters)):
            return True

    new_steps = {step.id: step for step in new.steps}
    old_order = [step.id for step in old.steps if step.id in new_steps]
    old_ids = {step.id for step in old.steps}
    new_order = [step.id for step in new.steps if step.id in old_ids]
    if old_order != new_order:
        return True
    for idx, old_step in enumerate(old.steps):
        if old_step.id not in new_steps:
            if old_step.kind in ("gate", "ask"):
                return True
            if any(later.kind in ("gate", "ask") for later in old.steps[idx + 1 :]):
                return True
            continue
        if _step_widened(old_step, new_steps[old_step.id]):
            return True
    for sid in new_steps:
        if sid not in old_ids:
            return True
    return False


def _unified_diff(old_text: str, new_text: str, label: str) -> str:
    lines = list(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{label}" if old_text else "/dev/null",
            tofile=f"b/{label}",
            lineterm="\n",
        )
    )
    return "".join(lines)


def _approved_snapshot_path(store: RulesStore, rule_id: str, digest: str) -> Path | None:
    if not is_valid_slug(rule_id) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    return store.backups_dir / f"approved-{rule_id}-{digest[:16]}.toml.bak"


def _save_approved_snapshot(store: RulesStore, rule_id: str, digest: str, text: str) -> None:
    path = _approved_snapshot_path(store, rule_id, digest)
    if path is None:
        return
    with suppress(OSError):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = path.parent / f".{path.name}.{secrets.token_hex(4)}.tmp"
        fd = os.open(
            tmp,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | platform.O_NOFOLLOW | platform.O_BINARY,
            0o600,
        )
        try:
            view = memoryview(text.encode("utf-8"))
            while view:
                view = view[os.write(fd, view) :]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)


def _load_approved_snapshot(store: RulesStore, rule_id: str, digest: str | None) -> str | None:
    if not digest:
        return None
    path = _approved_snapshot_path(store, rule_id, digest)
    if path is None or not path.is_file() or path.is_symlink():
        return None
    with suppress(OSError, UnicodeDecodeError):
        return path.read_text(encoding="utf-8")
    return None


def _hook_url(app: FastAPI, hook_id: str | None) -> str | None:
    if not hook_id:
        return None
    relay = getattr(app.state, "relay", None)
    cfg: ServerConfig | None = getattr(app.state, "config", None)
    relay_url = getattr(relay, "url", None) if relay is not None else None
    if not relay_url or cfg is None or not cfg.wormhole_room_id:
        return None
    return f"{relay_url.rstrip('/')}/v1/hooks/{cfg.wormhole_room_id}/{hook_id}"


def _relay_note(app: FastAPI, spec: RuleSpec | None) -> str | None:
    if spec is None or spec.when.kind != "webhook":
        return None
    relay = getattr(app.state, "relay", None)
    if relay is None or not getattr(relay, "url", None) or not getattr(relay, "connected", False):
        return words.RULE_RELAY_MISSING
    return None


def _schedule_next_due(spec: RuleSpec) -> str | None:
    if spec.when.kind != "schedule":
        return None
    slot = next_scheduled_slot(spec.when, after=datetime.now(UTC))
    return format_utc(slot.at) if slot is not None else None


def _rule_summary_line(spec: RuleSpec | None, project_path: str) -> str:
    if spec is None:
        return Path(project_path).name
    project_name = Path(project_path).name
    when = spec.when
    if when.kind == "schedule":
        if when.time and when.days:
            if when.days == ("mon", "tue", "wed", "thu", "fri"):
                when_text = f"Weekdays {when.time}"
            elif when.days == ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
                when_text = f"Daily {when.time}"
            else:
                when_text = f"{', '.join(d.title() for d in when.days)} {when.time}"
        else:
            when_text = f"Schedule ({when.zone})"
    elif when.kind == "local":
        when_text = f"When {when.event.replace('_', ' ')}" if when.event else "Local event"
    elif when.kind == "github":
        when_text = f"GitHub {when.event.replace('_', ' ')}" if when.event else "GitHub"
    else:
        when_text = "On web message"
    parts = [when_text, project_name, spec.who.agent]
    if spec.where.copy:
        parts.append("own copy")
    return ", ".join(parts)


# ------------------------------------------------------------------ decision queue & waiting helpers


def _held_decision_from_row(
    run: Mapping[str, Any],
    step: Mapping[str, Any],
    *,
    title: str,
    project_path: str,
) -> dict[str, Any]:
    rule_id = str(run.get("rule_id") or run["owner_id"])
    step_run_id = str(step["step_run_id"])
    step_state = str(step["state"])
    kind = str(step["kind"])
    effect = str(step["effect"])
    is_uncertain = step_state == "uncertain"
    stored = _parse_json_any(step.get("result_json"), {})
    payload = stored.get("payload") if isinstance(stored, dict) and isinstance(stored.get("payload"), dict) else {}
    action = payload.get("action")
    started_at = str(step.get("started_at") or run.get("started_at") or "")
    proof_text = json.dumps(payload, indent=2, ensure_ascii=False) if payload else None
    if is_uncertain:
        why = "uncertain"
        line = str(step.get("error") or run.get("summary") or words.RULE_UNCERTAIN)
        must_read_reason: str | None = words.RULE_UNCERTAIN
        order_why = "approval"
        actions = [
            {"do": "review", "title": words.DECISION_REVIEW, "irreversible": True, "quiet": False},
            {"do": "deny", "title": words.REFUSE, "irreversible": False, "quiet": True},
        ]
        question_id = None
        options: list[str] = []
        allow_custom = None
    elif kind == "ask":
        why = "question"
        line = str(payload.get("question") or run.get("summary") or "Waiting for your answer")
        must_read_reason = None
        order_why = "question"
        actions = []
        question_id = step_run_id
        raw_opts = payload.get("options")
        options = [str(opt) for opt in raw_opts] if isinstance(raw_opts, list) else []
        allow_custom = True
    else:
        why = "rule_step"
        line = f"Waiting to {action}" if action else str(run.get("summary") or "Waiting for approval")
        must_read_reason = words.DECISION_MUST_READ_AT_STAKE
        order_why = "approval"
        actions = [
            {"do": "review", "title": words.DECISION_REVIEW, "irreversible": True, "quiet": False},
            {"do": "deny", "title": words.REFUSE, "irreversible": False, "quiet": True},
        ]
        question_id = None
        options = []
        allow_custom = None
    return {
        "rule_id": rule_id,
        "step_run_id": step_run_id,
        "run_id": str(run["run_id"]),
        "session_id": str(run["session_id"]) if run.get("session_id") else None,
        "payload_sha256": str(step.get("payload_sha256") or "") or None,
        "effect": effect,
        "is_uncertain": is_uncertain,
        "title": title,
        "project": Path(project_path).name if project_path else "",
        "project_path": project_path,
        "why": why,
        "line": line,
        "question_id": question_id,
        "options": options,
        "allow_custom": allow_custom,
        "must_read_reason": must_read_reason,
        "proof": {"kind": "rule_step" if why != "question" else "question", "text": proof_text, "note": None, "images": []},
        "actions": actions,
        "order": order_of("needs_you", order_why, started_at),
        "updated_at": started_at,
    }


async def held_rule_decisions(
    store: RulesStore,
    *,
    known_projects: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Return held and uncertain rule steps formatted for `speaking_api.py`'s `/api/decisions`."""
    open_runs = await store.load_open_runs("rule")
    if not open_runs:
        return []
    states = {str(row["id"]): row for row in await store.list_rule_states()}
    names: dict[str, str] = {}
    items: list[dict[str, Any]] = []
    for run in open_runs:
        rule_id = str(run.get("rule_id") or run["owner_id"])
        state = states.get(rule_id)
        project_path = str(state["project_path"]) if state is not None else ""
        if known_projects is not None:
            if not project_path or os.path.realpath(project_path) not in known_projects:
                continue
        if rule_id not in names:
            name = rule_id
            if project_path:
                with suppress(Refused, RuleFileError, OSError):
                    spec, _, _ = await asyncio.to_thread(read_rule_toml, project_path, rule_id)
                    name = spec.name
            names[rule_id] = name
        for step in run.get("steps") or ():
            if str(step.get("state")) in ("waiting_approval", "uncertain"):
                items.append(
                    _held_decision_from_row(run, step, title=names[rule_id], project_path=project_path)
                )
    return items


# ------------------------------------------------------------------ suggestion helpers


def _suggestion_diff(old_text: str, new_text: str, label: str) -> str:
    return _unified_diff(old_text, new_text, label)


def _append_preview_text(existing: str, line: str) -> str:
    clean = line.strip()
    if not existing:
        return f"{clean}\n"
    if existing.endswith("\n"):
        return f"{existing}{clean}\n"
    return f"{existing}\n{clean}\n"


def _parse_rule_draft(raw: str) -> RuleSpec:
    stripped = raw.strip()
    if not stripped:
        raise RuleFileError(words.RULE_ACCEPT_NEEDS_RULE_SPEC)
    if stripped.startswith("{"):
        try:
            loaded = json.loads(stripped)
        except ValueError as exc:
            raise RuleFileError(words.RULE_ACCEPT_NEEDS_RULE_SPEC) from exc
        if not isinstance(loaded, dict):
            raise RuleFileError(words.RULE_ACCEPT_NEEDS_RULE_SPEC)
        return rule_from_dict(loaded)
    return parse_rule_toml(stripped)


def _spec_has_secret(data: Mapping[str, Any], values: Values | None) -> bool:
    def _walk(node: Any, key: str = "") -> bool:
        if isinstance(node, str):
            if key in ("schema", "kind", "effect", "action", "when", "mode", "session"):
                return False
            return _contains_secret(node, values)
        if isinstance(node, Mapping):
            return any(_walk(v, str(k)) for k, v in node.items())
        if isinstance(node, (list, tuple)):
            return any(_walk(item, key) for item in node)
        return False

    return _walk(data)


def _rule_draft_has_secret(draft: str, values: Values | None) -> bool:
    if not draft.strip():
        return False
    if values is not None and values.out_of(draft) != draft:
        return True
    try:
        spec = _parse_rule_draft(draft)
    except RuleSecretError:
        return True
    except RuleFileError:
        return _contains_secret(draft, values)
    return _spec_has_secret(spec.to_dict(), values)


def _inspect_suggestion_target(row: Mapping[str, Any]) -> tuple[str, str | None, str]:
    """Return `(target_file, current_hash, diff_preview)` for a pending suggestion."""
    project_path = str(row["project_path"])
    target = str(row["target"])
    draft = str(row.get("draft_content") or "")
    sentence = str(row.get("sentence") or "")

    if target in ("agents_md", "claude_md"):
        forced = None if target == "agents_md" else "CLAUDE.md"
        line = draft.strip() or sentence.strip()
        try:
            spot, exists = resolve_instruction_target(project_path, forced)
        except (Refused, RuleFileError, OSError):
            return ("AGENTS.md" if target == "agents_md" else "CLAUDE.md"), None, line
        if exists:
            try:
                with spots.held(spot) as folder:
                    raw, _ = _read_regular_no_symlink(
                        folder, spot.name, max_bytes=MAX_INSTRUCTION_BYTES
                    )
            except (Refused, FileNotFoundError, OSError):
                return spot.name, None, line
            if len(raw) > MAX_INSTRUCTION_BYTES:
                return spot.name, None, line
            current_hash = rule_hash(raw)
            try:
                existing_text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return spot.name, current_hash, line
            updated = _append_preview_text(existing_text, line)
            return spot.name, current_hash, _suggestion_diff(existing_text, updated, spot.name)
        updated = _append_preview_text("", line)
        return spot.name, None, _suggestion_diff("", updated, spot.name)

    try:
        spec = _parse_rule_draft(draft)
    except RuleFileError:
        return "rule", None, draft
    rel = rule_rel_path(spec.id)
    new_text = format_rule_toml(spec)
    try:
        _, old_text, current_hash = read_rule_toml(project_path, spec.id)
    except (Refused, RuleFileError, OSError):
        return rel, None, _suggestion_diff("", new_text, rel)
    return rel, current_hash, _suggestion_diff(old_text, new_text, rel)


def _public_suggestion(
    row: Mapping[str, Any],
    *,
    target_file: str | None = None,
    current_hash: str | None = None,
    diff_preview: str | None = None,
    values: Values | None = None,
) -> dict[str, Any]:
    evidence = _parse_json_any(row.get("evidence_json"), {})
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "source": str(row["source"]),
        "project_path": str(row["project_path"]),
        "fingerprint": row.get("fingerprint"),
        "target": str(row["target"]),
        "sentence": _scrub_text(str(row.get("sentence") or ""), values) or "",
        "draft_content": _scrub_text(str(row.get("draft_content") or ""), values) or "",
        "evidence": _scrub_json_value(evidence, values),
        "status": str(row.get("status") or "pending"),
        "last_offered_at": row.get("last_offered_at"),
        "snooze_until": row.get("snooze_until"),
        "created_at": str(row.get("created_at") or ""),
    }
    if target_file is not None:
        out["target_file"] = target_file
        out["current_hash"] = current_hash
    if diff_preview is not None:
        out["diff_preview"] = _scrub_text(diff_preview, values) or ""
    return out


async def _emit_offer_updated(request: Request, suggestion: dict[str, Any]) -> None:
    events = getattr(request.app.state, "events", None)
    if events is None:
        return
    with suppress(Exception):
        if hasattr(events, "rule_offer_updated"):
            await events.rule_offer_updated(suggestion)
        else:
            await events.broadcast({"type": "rule_offer_updated", "suggestion": suggestion})


def _suggestion_fingerprint(row: Mapping[str, Any]) -> str:
    return str(row.get("fingerprint") or "").strip() or rule_hash(
        f"{row['target']}:{row['sentence']}"
    )


def _suggestion_lock(store: RulesStore, suggestion_id: str) -> asyncio.Lock:
    locks = _SUGGESTION_LOCKS.setdefault(store, {})
    lock = locks.get(suggestion_id)
    if lock is None:
        lock = asyncio.Lock()
        locks[suggestion_id] = lock
    return lock


async def _transition_suggestion(
    store: RulesStore,
    suggestion_id: str,
    *,
    expected_status: str = "pending",
    extra_values: Values | None = None,
    **updates: Any,
) -> dict[str, Any] | None:
    allowed = {"sentence", "draft_content", "evidence_json", "status", "last_offered_at", "snooze_until"}
    fields: dict[str, Any] = {}
    for key, value in updates.items():
        if key not in allowed:
            raise ValueError(f"Unknown rule_suggestions field: {key!r}")
        if key in ("sentence", "draft_content"):
            fields[key] = _store_scrub_text(value, extra_values)
        else:
            fields[key] = value
    if not fields:
        return None

    async def _op() -> dict[str, Any] | None:
        async with store.db._connect(isolation_level=None) as conn:
            conn.row_factory = aiosqlite.Row
            await store.db._configure_conn(conn, synchronous="FULL")
            await conn.execute("BEGIN IMMEDIATE")
            try:
                set_clause = ", ".join(f"{col} = ?" for col in fields)
                cur = await conn.execute(
                    f"UPDATE rule_suggestions SET {set_clause} WHERE id = ? AND status = ?",
                    [*fields.values(), suggestion_id, expected_status],
                )
                if not cur.rowcount:
                    await conn.execute("ROLLBACK")
                    return None
                async with conn.execute(
                    "SELECT * FROM rule_suggestions WHERE id = ?", (suggestion_id,)
                ) as found:
                    row = await found.fetchone()
                await conn.execute("COMMIT")
                return dict(row) if row is not None else None
            except Exception:
                with suppress(sqlite3.OperationalError):
                    await conn.execute("ROLLBACK")
                raise

    return await store.db._run_write(_op)


async def record_agent_suggestion(
    store: RulesStore,
    project_path: str,
    arguments: Mapping[str, Any],
    *,
    extra_values: Values | None = None,
    emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Validate and persist a read-only agent `suggest_rule` proposal without editing files."""
    canonical = os.path.realpath(project_path)
    if not os.path.isdir(canonical):
        raise ValueError(words.NO_SUCH_FOLDER)
    sentence = arguments.get("sentence")
    if not isinstance(sentence, str) or not sentence.strip():
        raise ValueError("Suggestion text can’t be empty or contain control characters.")
    if len(sentence) > MAX_SENTENCE_LEN or _CONTROL_RE.search(sentence) is not None:
        raise ValueError("Suggestion text can’t be empty or contain control characters.")
    target = arguments.get("target") or "rule"
    if not isinstance(target, str) or target not in ("rule", "agents_md", "claude_md"):
        raise ValueError("Target must be 'rule', 'agents_md', or 'claude_md'.")
    draft_content = arguments.get("draft_content") or ""
    if not isinstance(draft_content, str):
        raise ValueError("Draft content must be text.")
    if len(draft_content) > MAX_FILE_BYTES or _CONTROL_RE.search(draft_content) is not None:
        raise ValueError("Draft content can’t contain control characters or exceed size limits.")
    reason = arguments.get("reason") or ""
    if not isinstance(reason, str):
        raise ValueError("Reason must be text.")
    if len(reason) > MAX_REASON_LEN or _CONTROL_RE.search(reason) is not None:
        raise ValueError("Reason can’t contain control characters or exceed size limits.")

    values = combine_values(extra_values, await _project_values(canonical))
    draft_has_secret = (
        _rule_draft_has_secret(draft_content, values)
        if target == "rule"
        else _contains_secret(draft_content, values)
    )
    if (
        _contains_secret(sentence, values)
        or _contains_secret(reason, values)
        or draft_has_secret
    ):
        raise ValueError(words.RULE_SECRET_FOUND)

    evidence = {"reason": reason.strip()} if reason.strip() else {}
    row = await store.create_suggestion(
        source="agent",
        project_path=canonical,
        fingerprint=None,
        target=target,
        sentence=sentence.strip(),
        draft_content=draft_content,
        evidence_json=evidence,
        status="pending",
        last_offered_at=utc_now(),
        extra_values=values,
    )
    target_file, current_hash, diff_preview = await asyncio.to_thread(_inspect_suggestion_target, row)
    public = _public_suggestion(
        row,
        target_file=target_file,
        current_hash=current_hash,
        diff_preview=diff_preview,
        values=values,
    )
    if emit is not None:
        with suppress(Exception):
            await emit({"type": "rule_offer_updated", "suggestion": public})
    return public


async def visible_suggestions(
    store: RulesStore,
    *,
    project_path: str | None = None,
    known_projects: set[str] | None = None,
) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    rows = await store.list_suggestions(project_path=project_path, status="pending")
    if not rows:
        return []
    dismissals = {
        (os.path.realpath(str(d["project_path"])), str(d["fingerprint"])): d
        for d in await store.list_dismissals(project_path=project_path)
    }
    values_cache: dict[str, Values | None] = {}
    items: list[dict[str, Any]] = []
    for row in rows:
        row_project = os.path.realpath(str(row["project_path"]))
        if known_projects is not None and row_project not in known_projects:
            continue
        if _is_snooze_active(row.get("snooze_until"), now):
            continue
        fp = _suggestion_fingerprint(row)
        dismissal = dismissals.get((row_project, fp))
        if dismissal is not None:
            if dismissal.get("reason") == "never":
                continue
            if _is_snooze_active(dismissal.get("snooze_until"), now):
                continue
        if row_project not in values_cache:
            values_cache[row_project] = await _project_values(row_project)
        target_file, current_hash, diff_preview = await asyncio.to_thread(_inspect_suggestion_target, row)
        items.append(
            _public_suggestion(
                row,
                target_file=target_file,
                current_hash=current_hash,
                diff_preview=diff_preview,
                values=values_cache[row_project],
            )
        )
    return items


# ------------------------------------------------------------------ rule serialization helpers


async def _load_rule_view(
    app: FastAPI,
    store: RulesStore,
    state: Mapping[str, Any],
    *,
    include_detail: bool = False,
) -> dict[str, Any]:
    rule_id = str(state["id"])
    project_path = str(state["project_path"])
    values = await _project_values(project_path)
    spec: RuleSpec | None = None
    file_text: str | None = None
    current_hash: str | None = None
    try:
        spec, file_text, current_hash = await asyncio.to_thread(read_rule_toml, project_path, rule_id)
    except (Refused, RuleFileError, OSError):
        pass
    enabled_hash = state.get("enabled_hash")
    file_changed = bool(
        state.get("paused_reason") == "file_changed"
        or (enabled_hash and current_hash != enabled_hash)
    )
    runs = await store.list_runs(rule_id=rule_id, owner_kind="rule", limit=1, offset=0)
    last_run = (
        _scrub_obj(dict(runs[0]), values, skip_keys=_OUTER_RUN_META_KEYS) if runs else None
    )
    hook_id = str(state["hook_id"]) if state.get("hook_id") else None
    has_secret_stored = (
        await asyncio.to_thread(store.secrets.has_secret, hook_id) if hook_id else False
    )
    view: dict[str, Any] = {
        "id": rule_id,
        "name": _scrub_text(spec.name if spec is not None else rule_id, values) or rule_id,
        "project_path": project_path,
        "file_path": str(state["file_path"]),
        "enabled": bool(state.get("enabled")),
        "enabled_hash": enabled_hash,
        "current_hash": current_hash,
        "file_changed": file_changed,
        "paused_reason": state.get("paused_reason"),
        "hook_id": hook_id,
        "hook_url": _hook_url(app, hook_id),
        "has_webhook_secret": has_secret_stored,
        "next_due_at": state.get("next_due_at"),
        "consecutive_failures": int(state.get("consecutive_failures") or 0),
        "alerted_stop": bool(state.get("alerted_stop")),
        "summary": _scrub_text(_rule_summary_line(spec, project_path), values) or "",
        "last_run": last_run,
        "relay_note": _relay_note(app, spec),
        "spec": _scrub_obj(spec.to_dict(), values) if spec is not None else None,
        "updated_at": state.get("updated_at"),
    }
    if include_detail:
        diff: str | None = None
        if file_changed and file_text is not None:
            prior = await asyncio.to_thread(_load_approved_snapshot, store, rule_id, enabled_hash)
            if prior is not None:
                diff = _scrub_text(
                    _unified_diff(prior, file_text, str(state["file_path"])), values
                )
        open_runs = [
            run
            for run in await store.load_open_runs("rule")
            if str(run.get("rule_id") or run["owner_id"]) == rule_id
        ]
        active_run = (
            _scrub_run_row(open_runs[0], list(open_runs[0].get("steps") or ()), values)
            if open_runs
            else None
        )
        held_steps = [
            _scrub_obj(
                _held_decision_from_row(
                    run,
                    step,
                    title=view["name"],
                    project_path=project_path,
                ),
                values,
                skip_keys=_OUTER_DECISION_META_KEYS,
            )
            for run in open_runs
            for step in run.get("steps") or ()
            if str(step.get("state")) in ("waiting_approval", "uncertain")
        ]
        view["diff"] = diff
        view["file_content"] = _scrub_text(file_text, values)
        view["active_run"] = active_run
        view["held_steps"] = held_steps
    return view


def _scrub_run_row(run: Mapping[str, Any], steps: list[dict[str, Any]], values: Values | None) -> dict[str, Any]:
    clean_run = _scrub_obj(
        {k: v for k, v in run.items() if k != "steps"},
        values,
        skip_keys=_OUTER_RUN_META_KEYS,
    )
    clean_steps = [
        _scrub_obj(
            dict(step),
            values,
            skip_keys=_OUTER_STEP_META_KEYS,
            json_keys=frozenset({"result_json"}),
        )
        for step in steps
    ]
    clean_run["steps"] = clean_steps
    return clean_run


async def _validate_rule_payload(
    raw_spec: Mapping[str, Any],
    project_path: str,
    *,
    expected_slug: str | None = None,
) -> tuple[RuleSpec, Values | None]:
    values = await _project_values(project_path)
    if _spec_contains_project_secret(raw_spec, values):
        raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND)
    try:
        spec = rule_from_dict(raw_spec, expected_slug=expected_slug)
    except RuleSecretError as exc:
        raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND) from exc
    except RuleFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return spec, values


async def _require_webhook_key_available(store: RulesStore) -> None:
    key = await asyncio.to_thread(store.secrets._write_key)
    if key is None:
        raise HTTPException(status_code=503, detail=words.RULE_KEY_UNAVAILABLE)


def _require_store_runner_triggers(request: Request) -> tuple[RulesStore, RulesRunner, RulesTriggers]:
    state = request.app.state
    store: RulesStore = state.rules_store
    runner: RulesRunner = state.rules_runner
    triggers: RulesTriggers = state.rules_triggers
    return store, runner, triggers


# ------------------------------------------------------------------ route registration


def register_rules_routes(
    app: FastAPI,
    require_auth: Guard,
    require_this_mac: Guard,
) -> None:
    """Register all `/api/rules*` routes, placing literal paths before `/api/rules/{rule_id}`."""
    look_guards = [Depends(require_auth), allow("look")]
    answer_guards = [Depends(require_auth), allow("answer")]
    all_guards = [Depends(require_auth), allow("all")]
    mac_guards = [Depends(require_auth), Depends(require_this_mac), allow("mac_only")]

    @app.get("/api/rules", dependencies=look_guards)
    async def get_rules(request: Request) -> dict[str, Any]:
        store, _, _ = _require_store_runner_triggers(request)
        globals_row = await store.get_globals()
        paused_all = bool(globals_row["paused_all"])
        disk_paused = bool(globals_row["disk_paused"])
        states = await store.list_rule_states()
        known = await _known_projects(request) if _is_remote(request) else None

        rules_list: list[dict[str, Any]] = []
        waiting_items: list[dict[str, Any]] = []
        for state in states:
            if known is not None and os.path.realpath(str(state["project_path"])) not in known:
                continue
            view = await _load_rule_view(app, store, state)
            rules_list.append(view)
            if state.get("paused_reason") in _ATTENTION_PAUSED_REASONS:
                waiting_items.append(
                    {
                        "kind": "rule_paused",
                        "rule_id": view["id"],
                        "title": view["name"],
                        "reason": state["paused_reason"],
                        "project_path": view["project_path"],
                    }
                )

        held = await held_rule_decisions(store, known_projects=known)
        for item in held:
            values = await _project_values(str(item.get("project_path") or ""))
            waiting_items.append(
                {
                    "kind": "step_hold",
                    **_scrub_obj(item, values, skip_keys=_OUTER_DECISION_META_KEYS),
                }
            )

        suggestions = await visible_suggestions(store, known_projects=known)
        on_count = sum(1 for item in rules_list if item["enabled"])
        paused_count = len(rules_list) - on_count
        counts = {
            "on": on_count,
            "paused": paused_count,
            "waiting": len(waiting_items),
            "suggestions": len(suggestions),
            "total": len(rules_list),
            "summary": words.rule_summary(on_count, len(waiting_items), paused_all=paused_all),
        }
        return {
            "paused_all": paused_all,
            "disk_paused": disk_paused,
            "counts": counts,
            "waiting": waiting_items,
            "suggestions": suggestions,
            "rules": rules_list,
        }

    @app.post("/api/rules/pause-all", dependencies=answer_guards)
    async def pause_all_rules(body: PauseAllRequest, request: Request) -> dict[str, Any]:
        _, runner, triggers = _require_store_runner_triggers(request)
        globals_row = await runner.pause_all(body.paused)
        await triggers.refresh_hooks_state()
        return {
            "paused_all": bool(globals_row["paused_all"]),
            "disk_paused": bool(globals_row["disk_paused"]),
        }

    @app.post("/api/rules/preview", dependencies=look_guards)
    async def preview_rule(body: PreviewRuleRequest, request: Request) -> dict[str, Any]:
        canonical_project: str | None = None
        if body.project_path is not None and body.project_path.strip():
            canonical_project = await _ensure_project_allowed(request, body.project_path.strip())
        values = await _project_values(canonical_project)
        if _contains_secret(body.sentence, values):
            raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND)
        try:
            preview = parse_sentence(
                body.sentence,
                zone=body.zone,
                project_path=canonical_project,
            )
        except RuleSecretError as exc:
            raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND) from exc
        except RuleScheduleError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return preview.to_dict()

    @app.get("/api/rules/suggestions", dependencies=look_guards)
    async def get_rule_suggestions(
        request: Request,
        path: str | None = Query(default=None, max_length=4096),
    ) -> dict[str, Any]:
        store, _, _ = _require_store_runner_triggers(request)
        known: set[str] | None = None
        filter_path: str | None = None
        if path is not None and path.strip():
            filter_path = await _ensure_project_allowed(request, path.strip())
        elif _is_remote(request):
            known = await _known_projects(request)
        suggestions = await visible_suggestions(
            store, project_path=filter_path, known_projects=known
        )
        return {"suggestions": suggestions}

    @app.post("/api/rules/suggestions", dependencies=mac_guards)
    async def create_rule_suggestion(
        body: CreateSuggestionRequest, request: Request
    ) -> dict[str, Any]:
        store, _, _ = _require_store_runner_triggers(request)
        project_path = await _ensure_existing_project_allowed(request, body.project_path)
        values = await _project_values(project_path)
        if (
            _CONTROL_RE.search(body.sentence) is not None
            or _CONTROL_RE.search(body.draft_content) is not None
            or not body.sentence.strip()
        ):
            raise HTTPException(
                status_code=422,
                detail="Suggestion text can’t be empty or contain control characters.",
            )
        # Parse rule drafts first so numeric fields like `max_tokens = 100000` do not trip `has_secret`.
        draft_has_secret = (
            _rule_draft_has_secret(body.draft_content, values)
            if body.target == "rule"
            else _contains_secret(body.draft_content, values)
        )
        if _contains_secret(body.sentence, values) or draft_has_secret:
            raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND)
        row = await store.create_suggestion(
            source=body.source,
            project_path=project_path,
            fingerprint=body.fingerprint,
            target=body.target,
            sentence=body.sentence.strip(),
            draft_content=body.draft_content,
            evidence_json=body.evidence,
            status="pending",
            last_offered_at=utc_now(),
        )
        target_file, current_hash, diff_preview = await asyncio.to_thread(_inspect_suggestion_target, row)
        public = _public_suggestion(
            row,
            target_file=target_file,
            current_hash=current_hash,
            diff_preview=diff_preview,
            values=values,
        )
        await _emit_offer_updated(request, public)
        return {"suggestion": public}

    @app.post("/api/rules/suggestions/{suggestion_id}/accept", dependencies=all_guards)
    async def accept_rule_suggestion(
        suggestion_id: str,
        body: AcceptSuggestionRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        store, _, triggers = _require_store_runner_triggers(request)
        if not body.confirm:
            raise HTTPException(status_code=400, detail=words.RULE_CONFIRM_REQUIRED)
        if "expected_hash" not in body.model_fields_set:
            raise HTTPException(status_code=422, detail="expected_hash is required.")
        async with _suggestion_lock(store, suggestion_id):
            row = await store.get_suggestion(suggestion_id)
            if row is None:
                raise HTTPException(status_code=404, detail=words.RULE_SUGGESTION_NOT_FOUND)
            project_path = await _ensure_project_allowed(request, str(row["project_path"]))
            if str(row["status"]) != "pending":
                raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)

            values = await _project_values(project_path)
            edited_sentence: str | None = None
            if body.sentence is not None:
                if not body.sentence.strip() or _CONTROL_RE.search(body.sentence) is not None:
                    raise HTTPException(
                        status_code=422,
                        detail="Suggestion text can’t be empty or contain control characters.",
                    )
                if _contains_secret(body.sentence, values):
                    raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND)
                edited_sentence = body.sentence.strip()

            target = str(row["target"])
            if target in ("agents_md", "claude_md"):
                require_rights(request, "mac_only")
                line = edited_sentence if edited_sentence is not None else (
                    str(row.get("draft_content") or "").strip() or str(row["sentence"]).strip()
                )
                if _contains_secret(line, values):
                    raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND)
                forced = None if target == "agents_md" else "CLAUDE.md"
                try:
                    written = await asyncio.to_thread(
                        append_instruction_line,
                        project_path,
                        line,
                        target=forced,
                        expected_hash=body.expected_hash,
                        backup_dir=store.backups_dir,
                        extra_values=values,
                    )
                except RuleSecretError as exc:
                    raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND) from exc
                except RuleFileConflictError as exc:
                    raise HTTPException(status_code=409, detail=exc.detail) from exc
                except RuleFileError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                except Refused as exc:
                    raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
                updated = await _transition_suggestion(
                    store,
                    suggestion_id,
                    status="accepted",
                    extra_values=values,
                    **({"sentence": edited_sentence} if edited_sentence is not None else {}),
                )
                if updated is None:
                    raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)
                public = _public_suggestion(updated, target_file=written.rel_path, current_hash=written.sha256, values=values)
                await _emit_offer_updated(request, public)
                return {
                    "suggestion": public,
                    "target_file": written.rel_path,
                    "sha256": written.sha256,
                    "backup_path": written.backup_path,
                }

            # target == "rule"
            if body.spec is not None:
                raw_spec = dict(body.spec)
            else:
                try:
                    parsed = _parse_rule_draft(str(row.get("draft_content") or ""))
                except RuleSecretError as exc:
                    raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND) from exc
                except RuleFileError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                raw_spec = parsed.to_dict()
            if edited_sentence is not None:
                raw_spec["sentence"] = edited_sentence
            spec, values = await _validate_rule_payload(raw_spec, project_path)

            existing = await store.get_rule_state(spec.id)
            old_spec: RuleSpec | None = None
            widened = False
            if existing is not None:
                if os.path.realpath(str(existing["project_path"])) != os.path.realpath(project_path):
                    raise HTTPException(status_code=409, detail=words.RULE_ALREADY_EXISTS)
                if body.expected_hash is None:
                    raise HTTPException(status_code=409, detail=words.RULE_ALREADY_EXISTS)
                with suppress(Refused, RuleFileError, OSError):
                    old_spec, _, _ = await asyncio.to_thread(read_rule_toml, project_path, spec.id)
                if _is_remote(request) and old_spec is not None:
                    if problem := _patch_requires_mac(old_spec, spec):
                        raise HTTPException(status_code=403, detail=problem)
                creating_hook = spec.when.kind == "webhook" and not existing.get("hook_id")
                widened = old_spec is None or _is_widening(old_spec, spec)
            else:
                if _is_remote(request):
                    if problem := _requires_mac_for_new_spec(spec):
                        raise HTTPException(status_code=403, detail=problem)
                creating_hook = spec.when.kind == "webhook"

            if _is_remote(request) and body.enable:
                raise HTTPException(status_code=403, detail=words.RULE_APPROVE_ON_MAC)
            if creating_hook:
                require_rights(request, "mac_only")
                response.headers["Cache-Control"] = "no-store"
                await _require_webhook_key_available(store)

            try:
                written = await asyncio.to_thread(
                    write_rule_toml, project_path, spec, expected_hash=body.expected_hash
                )
            except RuleSecretError as exc:
                raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND) from exc
            except RuleFileConflictError as exc:
                raise HTTPException(status_code=409, detail=exc.detail) from exc
            except RuleFileError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Refused as exc:
                raise HTTPException(status_code=exc.status, detail=exc.detail) from exc

            webhook_secret: str | None = None
            if existing is None:
                next_due = _schedule_next_due(spec) if body.enable else None
                await store.upsert_rule_state(
                    spec.id,
                    project_path=project_path,
                    file_path=written.rel_path,
                    enabled=body.enable,
                    enabled_hash=written.sha256 if body.enable else None,
                    next_due_at=next_due,
                )
                if body.enable:
                    await asyncio.to_thread(
                        _save_approved_snapshot, store, spec.id, written.sha256, format_rule_toml(spec)
                    )
                if creating_hook:
                    try:
                        _, webhook_secret = await store.rotate_webhook_secret(spec.id)
                    except RuleKeyUnavailableError as exc:
                        await store.delete_rule_state(spec.id)
                        with suppress(Refused, RuleFileError, OSError):
                            await asyncio.to_thread(delete_rule_toml, project_path, spec.id)
                        raise HTTPException(status_code=503, detail=exc.detail) from exc
            else:
                if creating_hook:
                    try:
                        _, webhook_secret = await store.rotate_webhook_secret(spec.id)
                    except RuleKeyUnavailableError as exc:
                        if old_spec is not None:
                            with suppress(Refused, RuleFileError, OSError):
                                await asyncio.to_thread(
                                    write_rule_toml, project_path, old_spec, expected_hash=written.sha256
                                )
                        raise HTTPException(status_code=503, detail=exc.detail) from exc
                was_enabled = bool(existing.get("enabled"))
                # Preserve hook_id and last_cursor; pause as file_changed when an enabled rule widens.
                updates: dict[str, Any] = {"file_path": written.rel_path}
                if was_enabled and widened:
                    updates["enabled"] = False
                    updates["paused_reason"] = "file_changed"
                elif was_enabled and not existing.get("paused_reason"):
                    updates["enabled_hash"] = written.sha256
                    if spec.when.kind == "schedule":
                        updates["next_due_at"] = _schedule_next_due(spec)
                    await asyncio.to_thread(
                        _save_approved_snapshot, store, spec.id, written.sha256, format_rule_toml(spec)
                    )
                elif body.enable and not _is_remote(request):
                    updates["enabled"] = True
                    updates["enabled_hash"] = written.sha256
                    updates["paused_reason"] = None
                    updates["consecutive_failures"] = 0
                    updates["alerted_stop"] = False
                    updates["next_due_at"] = _schedule_next_due(spec)
                    await asyncio.to_thread(
                        _save_approved_snapshot, store, spec.id, written.sha256, format_rule_toml(spec)
                    )
                elif spec.when.kind == "schedule" and not existing.get("paused_reason"):
                    updates["next_due_at"] = _schedule_next_due(spec)
                await store.update_rule_state(spec.id, **updates)

            updated = await _transition_suggestion(
                store,
                suggestion_id,
                status="accepted",
                extra_values=values,
                **({"sentence": edited_sentence} if edited_sentence is not None else {}),
            )
            if updated is None:
                raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)
            await triggers.refresh_hooks_state()
            public = _public_suggestion(updated, target_file=written.rel_path, current_hash=written.sha256, values=values)
            await _emit_offer_updated(request, public)
            state = await store.get_rule_state(spec.id)
            assert state is not None
            rule_view = await _load_rule_view(app, store, state, include_detail=True)
            out: dict[str, Any] = {"suggestion": public, "rule": rule_view, "sha256": written.sha256}
            if existing is not None:
                out["widened"] = widened
            if webhook_secret is not None:
                out["webhook_secret"] = webhook_secret
            return out

    @app.post("/api/rules/suggestions/{suggestion_id}/snooze", dependencies=answer_guards)
    async def snooze_rule_suggestion(
        suggestion_id: str,
        request: Request,
        body: SnoozeSuggestionRequest | None = None,
    ) -> dict[str, Any]:
        store, _, _ = _require_store_runner_triggers(request)
        async with _suggestion_lock(store, suggestion_id):
            row = await store.get_suggestion(suggestion_id)
            if row is None:
                raise HTTPException(status_code=404, detail=words.RULE_SUGGESTION_NOT_FOUND)
            project_path = await _ensure_project_allowed(request, str(row["project_path"]))
            if str(row["status"]) != "pending":
                raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)
            days = body.days if body is not None else DEFAULT_SNOOZE_DAYS
            until = format_utc(datetime.now(UTC) + timedelta(days=days))
            updated = await _transition_suggestion(
                store, suggestion_id, status="snoozed", snooze_until=until
            )
            if updated is None:
                raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)
            fp = row.get("fingerprint")
            if fp:
                await store.save_dismissal(
                    project_path=project_path,
                    fingerprint=str(fp),
                    pattern_json={"target": row["target"], "sentence": row["sentence"]},
                    reason="snooze",
                    snooze_until=until,
                )
            values = await _project_values(project_path)
            public = _public_suggestion(updated, values=values)
            await _emit_offer_updated(request, public)
            return {"suggestion": public}

    @app.post("/api/rules/suggestions/{suggestion_id}/never", dependencies=answer_guards)
    async def never_rule_suggestion(
        suggestion_id: str,
        request: Request,
        body: NeverSuggestionRequest | None = None,
    ) -> dict[str, Any]:
        store, _, _ = _require_store_runner_triggers(request)
        async with _suggestion_lock(store, suggestion_id):
            row = await store.get_suggestion(suggestion_id)
            if row is None:
                raise HTTPException(status_code=404, detail=words.RULE_SUGGESTION_NOT_FOUND)
            project_path = await _ensure_project_allowed(request, str(row["project_path"]))
            if str(row["status"]) != "pending":
                raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)
            fp = _suggestion_fingerprint(row)
            reason = body.reason.strip() if body is not None and body.reason.strip() else "never"
            updated = await _transition_suggestion(
                store, suggestion_id, status="dismissed", snooze_until=None
            )
            if updated is None:
                raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)
            await store.save_dismissal(
                project_path=project_path,
                fingerprint=fp,
                pattern_json={"target": row["target"], "sentence": row["sentence"]},
                reason=reason,
                snooze_until=None,
            )
            values = await _project_values(project_path)
            public = _public_suggestion(updated, values=values)
            await _emit_offer_updated(request, public)
            return {"suggestion": public, "fingerprint": fp}

    @app.delete("/api/rules/suggestions/{suggestion_id}", dependencies=answer_guards)
    async def delete_rule_suggestion(suggestion_id: str, request: Request) -> dict[str, Any]:
        store, _, _ = _require_store_runner_triggers(request)
        async with _suggestion_lock(store, suggestion_id):
            row = await store.get_suggestion(suggestion_id)
            if row is None:
                raise HTTPException(status_code=404, detail=words.RULE_SUGGESTION_NOT_FOUND)
            project_path = await _ensure_project_allowed(request, str(row["project_path"]))
            if str(row["status"]) != "pending":
                raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)
            updated = await _transition_suggestion(store, suggestion_id, status="dismissed")
            if updated is None:
                raise HTTPException(status_code=409, detail=words.RULE_SUGGESTION_NOT_PENDING)
            values = await _project_values(project_path)
            public = _public_suggestion(updated, values=values)
            await _emit_offer_updated(request, public)
            return {"deleted": True, "suggestion": public}

    @app.post("/api/rules", dependencies=all_guards)
    async def create_rule(
        body: CreateRuleRequest, request: Request, response: Response
    ) -> dict[str, Any]:
        store, _, triggers = _require_store_runner_triggers(request)
        if not body.confirm:
            raise HTTPException(status_code=400, detail=words.RULE_CONFIRM_REQUIRED)
        project_path = await _ensure_existing_project_allowed(request, body.project_path)
        spec, _ = await _validate_rule_payload(body.spec, project_path)
        if _is_remote(request):
            if problem := _requires_mac_for_new_spec(spec):
                raise HTTPException(status_code=403, detail=problem)
            if body.enabled:
                raise HTTPException(status_code=403, detail=words.RULE_APPROVE_ON_MAC)
        if spec.when.kind == "webhook":
            require_rights(request, "mac_only")
            response.headers["Cache-Control"] = "no-store"
            await _require_webhook_key_available(store)
        if await store.get_rule_state(spec.id) is not None:
            raise HTTPException(status_code=409, detail=words.RULE_ALREADY_EXISTS)
        try:
            written = await asyncio.to_thread(write_rule_toml, project_path, spec, expected_hash=None)
        except RuleSecretError as exc:
            raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND) from exc
        except RuleFileConflictError as exc:
            raise HTTPException(status_code=409, detail=words.RULE_ALREADY_EXISTS) from exc
        except RuleFileError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Refused as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc

        next_due = _schedule_next_due(spec) if body.enabled else None
        await store.upsert_rule_state(
            spec.id,
            project_path=project_path,
            file_path=written.rel_path,
            enabled=body.enabled,
            enabled_hash=written.sha256 if body.enabled else None,
            next_due_at=next_due,
        )
        if body.enabled:
            await asyncio.to_thread(
                _save_approved_snapshot, store, spec.id, written.sha256, format_rule_toml(spec)
            )
        webhook_secret: str | None = None
        if spec.when.kind == "webhook":
            try:
                _, webhook_secret = await store.rotate_webhook_secret(spec.id)
            except RuleKeyUnavailableError as exc:
                await store.delete_rule_state(spec.id)
                with suppress(Refused, RuleFileError, OSError):
                    await asyncio.to_thread(delete_rule_toml, project_path, spec.id)
                raise HTTPException(status_code=503, detail=exc.detail) from exc
        await triggers.refresh_hooks_state()
        state = await store.get_rule_state(spec.id)
        assert state is not None
        out = await _load_rule_view(app, store, state, include_detail=True)
        if webhook_secret is not None:
            out["webhook_secret"] = webhook_secret
        return out

    # Literal paths above must stay registered before `/api/rules/{rule_id}`.

    @app.get("/api/rules/{rule_id}", dependencies=look_guards)
    async def get_rule(rule_id: str, request: Request) -> dict[str, Any]:
        store, _, _ = _require_store_runner_triggers(request)
        state = await store.get_rule_state(rule_id)
        if state is None:
            raise HTTPException(status_code=404, detail=words.RULE_NOT_FOUND)
        await _ensure_project_allowed(request, str(state["project_path"]))
        return await _load_rule_view(app, store, state, include_detail=True)

    @app.patch("/api/rules/{rule_id}", dependencies=all_guards)
    async def patch_rule(
        rule_id: str,
        body: PatchRuleRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        store, _, triggers = _require_store_runner_triggers(request)
        if not body.confirm:
            raise HTTPException(status_code=400, detail=words.RULE_CONFIRM_REQUIRED)
        state = await store.get_rule_state(rule_id)
        if state is None:
            raise HTTPException(status_code=404, detail=words.RULE_NOT_FOUND)
        project_path = await _ensure_project_allowed(request, str(state["project_path"]))
        try:
            old_spec, old_text, old_hash = await asyncio.to_thread(read_rule_toml, project_path, rule_id)
        except (Refused, RuleFileError, OSError) as exc:
            raise HTTPException(status_code=409, detail=words.RULE_FILE_CHANGED) from exc
        if body.expected_hash != old_hash:
            raise HTTPException(status_code=409, detail=words.RULE_TARGET_CHANGED)

        raw_spec = dict(body.spec)
        raw_spec.setdefault("id", rule_id)
        new_spec, values = await _validate_rule_payload(raw_spec, project_path, expected_slug=rule_id)
        if _is_remote(request):
            if problem := _patch_requires_mac(old_spec, new_spec):
                raise HTTPException(status_code=403, detail=problem)
        creating_hook = new_spec.when.kind == "webhook" and not state.get("hook_id")
        if creating_hook:
            require_rights(request, "mac_only")
            response.headers["Cache-Control"] = "no-store"
            await _require_webhook_key_available(store)

        widened = _is_widening(old_spec, new_spec)
        new_text = format_rule_toml(new_spec)
        try:
            written = await asyncio.to_thread(
                write_rule_toml, project_path, new_spec, expected_hash=body.expected_hash
            )
        except RuleSecretError as exc:
            raise HTTPException(status_code=422, detail=words.RULE_SECRET_FOUND) from exc
        except RuleFileConflictError as exc:
            raise HTTPException(status_code=409, detail=exc.detail) from exc
        except RuleFileError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Refused as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from exc

        webhook_secret: str | None = None
        if creating_hook:
            try:
                _, webhook_secret = await store.rotate_webhook_secret(rule_id)
            except RuleKeyUnavailableError as exc:
                with suppress(Refused, RuleFileError, OSError):
                    await asyncio.to_thread(
                        write_rule_toml, project_path, old_spec, expected_hash=written.sha256
                    )
                raise HTTPException(status_code=503, detail=exc.detail) from exc

        was_enabled = bool(state.get("enabled"))
        if widened and was_enabled:
            # Keep the prior enabled_hash so the rule stays paused until reviewed on Mac.
            await store.update_rule_state(rule_id, enabled=False, paused_reason="file_changed")
        elif was_enabled and not state.get("paused_reason"):
            updates: dict[str, Any] = {"enabled_hash": written.sha256}
            if new_spec.when.kind == "schedule":
                updates["next_due_at"] = _schedule_next_due(new_spec)
            await store.update_rule_state(rule_id, **updates)
            await asyncio.to_thread(_save_approved_snapshot, store, rule_id, written.sha256, new_text)
        elif new_spec.when.kind == "schedule" and not state.get("paused_reason"):
            await store.update_rule_state(rule_id, next_due_at=_schedule_next_due(new_spec))

        await triggers.refresh_hooks_state()
        fresh = await store.get_rule_state(rule_id)
        assert fresh is not None
        out = await _load_rule_view(app, store, fresh, include_detail=True)
        out["widened"] = widened
        out["diff"] = _scrub_text(_unified_diff(old_text, new_text, written.rel_path), values)
        if webhook_secret is not None:
            out["webhook_secret"] = webhook_secret
        return out

    @app.delete("/api/rules/{rule_id}", dependencies=all_guards)
    async def delete_rule(rule_id: str, body: DeleteRuleRequest, request: Request) -> dict[str, Any]:
        store, runner, triggers = _require_store_runner_triggers(request)
        if not body.confirm:
            raise HTTPException(status_code=400, detail=words.RULE_CONFIRM_REQUIRED)
        state = await store.get_rule_state(rule_id)
        if state is None:
            raise HTTPException(status_code=404, detail=words.RULE_NOT_FOUND)
        project_path = await _ensure_project_allowed(request, str(state["project_path"]))
        try:
            await runner.delete_rule(rule_id)
        except RuleRunnerError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        removed_file = False
        if body.remove_file:
            try:
                removed_file = await asyncio.to_thread(delete_rule_toml, project_path, rule_id)
            except (Refused, RuleFileError, OSError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        await triggers.refresh_hooks_state()
        return {"deleted": True, "id": rule_id, "removed_file": removed_file}

    @app.post("/api/rules/{rule_id}/enable", dependencies=answer_guards)
    async def enable_rule(
        rule_id: str, body: EnableRuleRequest, request: Request
    ) -> dict[str, Any]:
        store, _, triggers = _require_store_runner_triggers(request)
        state = await store.get_rule_state(rule_id)
        if state is None:
            raise HTTPException(status_code=404, detail=words.RULE_NOT_FOUND)
        project_path = await _ensure_project_allowed(request, str(state["project_path"]))

        if not body.enabled:
            await store.update_rule_state(rule_id, enabled=False)
            await triggers.refresh_hooks_state()
            fresh = await store.get_rule_state(rule_id)
            assert fresh is not None
            return await _load_rule_view(app, store, fresh, include_detail=True)

        try:
            spec, file_text, current_hash = await asyncio.to_thread(
                read_rule_toml, project_path, rule_id
            )
        except (Refused, RuleFileError, OSError) as exc:
            raise HTTPException(status_code=409, detail=words.RULE_FILE_CHANGED) from exc
        if not body.expected_hash or body.expected_hash != current_hash:
            raise HTTPException(status_code=409, detail=words.RULE_FILE_CHANGED)

        is_approved = (
            state.get("enabled_hash") == current_hash
            and state.get("paused_reason") != "file_changed"
        )
        if not is_approved:
            if _is_remote(request):
                raise HTTPException(status_code=403, detail=words.RULE_APPROVE_ON_MAC)
            require_rights(request, "mac_only")
        else:
            require_rights(request, "all")

        await store.update_rule_state(
            rule_id,
            enabled=True,
            enabled_hash=current_hash,
            consecutive_failures=0,
            alerted_stop=False,
            paused_reason=None,
            next_due_at=_schedule_next_due(spec),
        )
        await asyncio.to_thread(_save_approved_snapshot, store, rule_id, current_hash, file_text)
        await triggers.refresh_hooks_state()
        fresh = await store.get_rule_state(rule_id)
        assert fresh is not None
        return await _load_rule_view(app, store, fresh, include_detail=True)

    @app.post("/api/rules/{rule_id}/run", dependencies=all_guards)
    async def run_rule_now(
        rule_id: str, body: RunRuleRequest, request: Request
    ) -> dict[str, Any]:
        store, runner, _ = _require_store_runner_triggers(request)
        if not body.confirm:
            raise HTTPException(status_code=400, detail=words.RULE_CONFIRM_REQUIRED)
        state = await store.get_rule_state(rule_id)
        if state is None:
            raise HTTPException(status_code=404, detail=words.RULE_NOT_FOUND)
        project_path = await _ensure_project_allowed(request, str(state["project_path"]))
        if state.get("paused_reason") == "file_changed":
            raise HTTPException(status_code=409, detail=words.RULE_FILE_CHANGED)
        enabled_hash = state.get("enabled_hash")
        if not enabled_hash:
            status = 403 if _is_remote(request) else 409
            raise HTTPException(status_code=status, detail=words.RULE_APPROVE_ON_MAC)
        paused_reason = state.get("paused_reason")
        if paused_reason:
            if paused_reason == "failed_three_times":
                detail = words.rule_failed_stop(int(state.get("consecutive_failures") or 3))
            elif paused_reason == "disk_low":
                detail = words.RULE_DISK_LOW
            else:
                detail = f"Rule is paused ({paused_reason})."
            raise HTTPException(status_code=409, detail=detail)
        if not state.get("enabled"):
            raise HTTPException(status_code=409, detail=words.RULE_TURN_ON_FIRST)
        try:
            spec, _, current_hash = await asyncio.to_thread(read_rule_toml, project_path, rule_id)
        except (Refused, RuleFileError, OSError) as exc:
            raise HTTPException(status_code=409, detail=words.RULE_FILE_CHANGED) from exc
        if current_hash != enabled_hash:
            await store.update_rule_state(rule_id, enabled=False, paused_reason="file_changed")
            raise HTTPException(status_code=409, detail=words.RULE_FILE_CHANGED)
        try:
            run = await runner.run_rule(
                rule_id,
                project_path=project_path,
                spec=spec,
                trigger_kind="manual",
            )
        except RuleRunnerError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        values = await _project_values(project_path)
        steps = await store.list_steps(str(run["run_id"]))
        return {"run": _scrub_run_row(run, steps, values)}

    @app.get("/api/rules/{rule_id}/runs", dependencies=look_guards)
    async def get_rule_runs(
        rule_id: str,
        request: Request,
        response: Response,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        store, _, _ = _require_store_runner_triggers(request)
        state = await store.get_rule_state(rule_id)
        if state is None:
            raise HTTPException(status_code=404, detail=words.RULE_NOT_FOUND)
        project_path = await _ensure_project_allowed(request, str(state["project_path"]))
        values = await _project_values(project_path)
        runs = await store.list_runs(
            rule_id=rule_id, owner_kind="rule", limit=limit, offset=offset
        )
        items: list[dict[str, Any]] = []
        for run in runs:
            steps = await store.list_steps(str(run["run_id"]))
            items.append(_scrub_run_row(run, steps, values))
        return {"runs": items, "limit": limit, "offset": offset}

    @app.post("/api/rules/{rule_id}/steps/{step_run_id}/decide", dependencies=answer_guards)
    async def decide_rule_step(
        rule_id: str,
        step_run_id: str,
        body: DecideRuleStepRequest,
        request: Request,
    ) -> dict[str, Any]:
        store, runner, _ = _require_store_runner_triggers(request)
        state = await store.get_rule_state(rule_id)
        if state is None:
            raise HTTPException(status_code=404, detail=words.RULE_NOT_FOUND)
        project_path = await _ensure_project_allowed(request, str(state["project_path"]))
        step_row = await store.get_step(step_run_id)
        if (
            step_row is None
            or step_row.get("owner_kind") != "rule"
            or step_row.get("owner_id") != rule_id
        ):
            raise HTTPException(status_code=404, detail=words.RULE_DECISION_CONFLICT)

        if body.decision in ("allow", "mark_done"):
            needs_all = (
                body.decision == "mark_done"
                or str(step_row.get("effect")) == "external_once"
                or str(step_row.get("kind")) == "gate"
                or str(step_row.get("state")) == "uncertain"
            )
            if needs_all:
                require_rights(request, "all")
        try:
            run = await runner.decide_step(
                rule_id,
                step_run_id,
                decision=body.decision,
                payload_sha256=body.payload_sha256,
                answer=body.answer,
                project_path=project_path,
            )
        except RuleRunnerError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        values = await _project_values(project_path)
        steps = await store.list_steps(str(run["run_id"]))
        return {"run": _scrub_run_row(run, steps, values)}

    @app.post("/api/rules/{rule_id}/hook/rotate", dependencies=mac_guards)
    async def rotate_rule_hook_secret(
        rule_id: str, request: Request, response: Response
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        store, _, triggers = _require_store_runner_triggers(request)
        state = await store.get_rule_state(rule_id)
        if state is None:
            raise HTTPException(status_code=404, detail=words.RULE_NOT_FOUND)
        project_path = str(state["project_path"])
        try:
            spec, _, _ = await asyncio.to_thread(read_rule_toml, project_path, rule_id)
        except (Refused, RuleFileError, OSError) as exc:
            raise HTTPException(status_code=409, detail=words.RULE_FILE_CHANGED) from exc
        if spec.when.kind != "webhook":
            raise HTTPException(status_code=400, detail=words.RULE_NOT_WEBHOOK)
        try:
            hook_id, secret = await store.rotate_webhook_secret(rule_id)
        except RuleKeyUnavailableError as exc:
            raise HTTPException(status_code=503, detail=exc.detail) from exc
        await triggers.refresh_hooks_state()
        return {
            "id": rule_id,
            "hook_id": hook_id,
            "hook_url": _hook_url(app, hook_id),
            "webhook_secret": secret,
            "relay_note": _relay_note(app, spec),
        }
