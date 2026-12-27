"""Schema, parser, validator, and canonical TOML writer for `.hypergravity/rules/<slug>.toml`.

Only declarative rule fields live in the TOML file. Local state (`enabled`, `enabled_hash`,
`hook_id`, secrets, cursors, failure counts, run history) is rejected so a cloned or pulled repo
cannot enable a rule, widen permissions, or hold credentials.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .efforts import is_effort
from .files.hiding import has_secret
from .models import is_valid_agent_id

SCHEMA_VERSION = 1
RULES_DIR_REL = ".hypergravity/rules"
MAX_FILE_BYTES = 256 * 1024
MAX_STEPS = 20
MAX_WEBHOOK_FILTERS = 10
MAX_LABELS = 20
MAX_COMMANDS = 50
MAX_PATHS = 50
MAX_OPTIONS = 10
MAX_NAME_LEN = 120
MAX_SENTENCE_LEN = 1000
MAX_TEXT_LEN = 4000
MAX_COMMAND_LEN = 500
MAX_PATH_LEN = 500
MAX_MODEL_LEN = 128
MAX_FILTER_KEY_LEN = 128
MAX_FILTER_VALUE_LEN = 256

MAX_MINUTES_RANGE = (1, 1440)
MAX_TOKENS_RANGE = (1_000, 10_000_000)
MAX_RUNS_PER_DAY_RANGE = (1, 48)
MAX_CONSECUTIVE_FAILURES_RANGE = (1, 3)
GITHUB_INTERVAL_RANGE = (60, 3600)
STEP_RETRIES_RANGE = (0, 5)
STEP_TIMEOUT_RANGE = (1, 86_400)

DEFAULT_MAX_MINUTES = 60
DEFAULT_MAX_TOKENS = 500_000
DEFAULT_MAX_RUNS_PER_DAY = 6
DEFAULT_MAX_CONSECUTIVE_FAILURES = 3
DEFAULT_GITHUB_INTERVAL = 300
DEFAULT_STEP_TIMEOUT = 1800

HARD_GATED_ACTIONS: frozenset[str] = frozenset(
    {"merge", "push", "publish", "send", "buy", "delete", "change_rule"}
)
TRIGGER_KINDS: tuple[str, ...] = ("schedule", "local", "github", "webhook")
WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MISSED_POLICIES: tuple[str, ...] = ("once", "skip")
LOCAL_EVENTS: tuple[str, ...] = ("check_failed", "branch_merged", "limit_reset")
GITHUB_EVENTS: tuple[str, ...] = (
    "issue_opened",
    "issue_labeled",
    "issue_updated",
    "pr_opened",
    "pr_updated",
    "pr_check_failed",
)
AUTHOR_FILTERS: tuple[str, ...] = ("any", "collaborator", "self")
WEBHOOK_SCHEMES: tuple[str, ...] = ("hmac_v1", "github")
FILTER_OPS: tuple[str, ...] = ("eq", "prefix", "contains")
SESSION_POLICIES: tuple[str, ...] = ("new", "same")
RULE_MODES: tuple[str, ...] = ("ask", "plan", "agent")
STEP_KINDS: tuple[str, ...] = ("agent", "command", "ask", "gate", "notify")
STEP_EFFECTS: tuple[str, ...] = ("read_only", "local_copy", "external_once")
STEP_WHEN_VALUES: tuple[str, ...] = ("always", "on_change", "on_failure")

LOCAL_ONLY_FIELDS: frozenset[str] = frozenset(
    {
        "enabled",
        "enabled_hash",
        "hook_id",
        "webhook_secret",
        "secret",
        "last_cursor",
        "cursors",
        "next_due_at",
        "consecutive_failures",
        "alerted_stop",
        "paused_reason",
        "failure_counts",
        "run_history",
    }
)

SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}", re.ASCII)
STEP_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}", re.ASCII)
TIME_RE = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)
FILTER_KEY_RE = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", re.ASCII)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LINE_BREAK_RE = re.compile(r"[\r\n]")
_CRON_BOUNDS: dict[str, tuple[int, int]] = {
    "minute": (0, 59),
    "hour": (0, 23),
    "dom": (1, 31),
    "month": (1, 12),
    "dow": (0, 6),  # Standard cron: 0 is Sunday.
}
_CRON_FIELDS = tuple(_CRON_BOUNDS)
_ROOT_KEYS = frozenset(
    {"schema", "id", "name", "sentence", "when", "where", "who", "may_do", "stop", "steps"}
)
_WHERE_KEYS = frozenset({"project_rel", "session", "copy"})
_WHO_KEYS = frozenset({"agent", "model", "effort"})
_MAY_DO_KEYS = frozenset({"mode", "commands", "paths"})
_STOP_KEYS = frozenset(
    {"max_minutes", "max_tokens", "max_runs_per_day", "max_consecutive_failures"}
)
_FILTER_KEYS = frozenset({"key", "op", "value"})
_STEP_KEYS = frozenset(
    {
        "id",
        "kind",
        "effect",
        "action",
        "prompt",
        "command",
        "question",
        "options",
        "when",
        "retries",
        "retry_from_checkpoint",
        "timeout_seconds",
    }
)
_WHEN_KEYS: dict[str, frozenset[str]] = {
    "schedule": frozenset({"kind", "days", "time", "zone", "missed_policy", *_CRON_FIELDS}),
    "local": frozenset({"kind", "event", "branch", "agent"}),
    "github": frozenset({"kind", "event", "interval_seconds", "labels", "author_filter", "branch"}),
    "webhook": frozenset({"kind", "scheme", "accept_queued", "filters"}),
}
_TOML_ESCAPES = {
    "\\": "\\\\",
    '"': '\\"',
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}


class RuleFileError(ValueError):
    """Raised when a rule TOML file or rule spec breaks the contract."""


class RuleSecretError(RuleFileError):
    """Raised when a rule field or comment appears to hold a secret value."""


@dataclass(frozen=True)
class WebhookFilter:
    key: str
    op: str
    value: str

    def to_dict(self) -> dict[str, str]:
        return {"key": self.key, "op": self.op, "value": self.value}


@dataclass(frozen=True)
class RuleWhen:
    kind: str
    days: tuple[str, ...] = ()
    time: str | None = None
    minute: str | None = None
    hour: str | None = None
    dom: str | None = None
    month: str | None = None
    dow: str | None = None
    zone: str | None = None
    missed_policy: str = "once"
    event: str | None = None
    branch: str | None = None
    agent: str | None = None
    interval_seconds: int = DEFAULT_GITHUB_INTERVAL
    labels: tuple[str, ...] = ()
    author_filter: str = "any"
    scheme: str = "hmac_v1"
    accept_queued: bool = False
    filters: tuple[WebhookFilter, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "schedule":
            out: dict[str, Any] = {"kind": "schedule"}
            if self.time is not None:
                out["days"] = list(self.days)
                out["time"] = self.time
            else:
                for field_name in _CRON_FIELDS:
                    value = getattr(self, field_name)
                    if value is not None:
                        out[field_name] = value
            out["zone"] = self.zone
            out["missed_policy"] = self.missed_policy
            return out
        if self.kind == "local":
            out = {"kind": "local", "event": self.event}
            if self.branch is not None:
                out["branch"] = self.branch
            if self.agent is not None:
                out["agent"] = self.agent
            return out
        if self.kind == "github":
            out = {
                "kind": "github",
                "event": self.event,
                "interval_seconds": self.interval_seconds,
                "labels": list(self.labels),
                "author_filter": self.author_filter,
            }
            if self.branch is not None:
                out["branch"] = self.branch
            return out
        return {
            "kind": "webhook",
            "scheme": self.scheme,
            "accept_queued": self.accept_queued,
            "filters": [item.to_dict() for item in self.filters],
        }


@dataclass(frozen=True)
class RuleWhere:
    project_rel: str = "."
    session: str = "new"
    copy: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"project_rel": self.project_rel, "session": self.session, "copy": self.copy}


@dataclass(frozen=True)
class RuleWho:
    agent: str = "local"
    model: str = "default"
    effort: str = "medium"

    def to_dict(self) -> dict[str, str]:
        return {"agent": self.agent, "model": self.model, "effort": self.effort}


@dataclass(frozen=True)
class RuleMayDo:
    mode: str = "agent"
    commands: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "commands": list(self.commands), "paths": list(self.paths)}


@dataclass(frozen=True)
class RuleStop:
    max_minutes: int = DEFAULT_MAX_MINUTES
    max_tokens: int = DEFAULT_MAX_TOKENS
    max_runs_per_day: int = DEFAULT_MAX_RUNS_PER_DAY
    max_consecutive_failures: int = DEFAULT_MAX_CONSECUTIVE_FAILURES

    def to_dict(self) -> dict[str, int]:
        return {
            "max_minutes": self.max_minutes,
            "max_tokens": self.max_tokens,
            "max_runs_per_day": self.max_runs_per_day,
            "max_consecutive_failures": self.max_consecutive_failures,
        }


@dataclass(frozen=True)
class RuleStep:
    id: str
    kind: str
    effect: str
    action: str | None = None
    prompt: str | None = None
    command: str | None = None
    question: str | None = None
    options: tuple[str, ...] = ()
    when: str = "always"
    retries: int = 0
    retry_from_checkpoint: bool = False
    timeout_seconds: int = DEFAULT_STEP_TIMEOUT

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "kind": self.kind, "effect": self.effect}
        if self.action is not None:
            out["action"] = self.action
        if self.prompt is not None:
            out["prompt"] = self.prompt
        if self.command is not None:
            out["command"] = self.command
        if self.question is not None:
            out["question"] = self.question
        if self.options:
            out["options"] = list(self.options)
        if self.when != "always":
            out["when"] = self.when
        if self.retries:
            out["retries"] = self.retries
        if self.retry_from_checkpoint:
            out["retry_from_checkpoint"] = True
        if self.kind in ("agent", "command") or self.timeout_seconds != DEFAULT_STEP_TIMEOUT:
            out["timeout_seconds"] = self.timeout_seconds
        return out


@dataclass(frozen=True)
class RuleSpec:
    schema: int
    id: str
    name: str
    sentence: str
    when: RuleWhen
    where: RuleWhere
    who: RuleWho
    may_do: RuleMayDo
    stop: RuleStop
    steps: tuple[RuleStep, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "id": self.id,
            "name": self.name,
            "sentence": self.sentence,
            "when": self.when.to_dict(),
            "where": self.where.to_dict(),
            "who": self.who.to_dict(),
            "may_do": self.may_do.to_dict(),
            "stop": self.stop.to_dict(),
            "steps": [step.to_dict() for step in self.steps],
        }


def is_valid_slug(slug: str) -> bool:
    return isinstance(slug, str) and SLUG_RE.fullmatch(slug) is not None


def rule_rel_path(slug: str) -> str:
    if not is_valid_slug(slug):
        raise RuleFileError("Invalid rule slug.")
    return f"{RULES_DIR_REL}/{slug}.toml"


def rule_hash(content: str | bytes) -> str:
    raw = content.encode("utf-8") if isinstance(content, str) else content
    return hashlib.sha256(raw).hexdigest()


# ------------------------------------------------------------------ validation helpers


def _check_keys(mapping: Mapping[str, Any], allowed: frozenset[str], section: str) -> None:
    if not isinstance(mapping, Mapping):
        raise RuleFileError(f"Section '{section}' must be a table.")
    for key in mapping:
        if not isinstance(key, str):
            raise RuleFileError(f"Section '{section}' has a non-string key.")
        if key in LOCAL_ONLY_FIELDS:
            raise RuleFileError(f"Field '{key}' is local-only and cannot be stored in a rule file.")
        if key not in allowed:
            if has_secret(key):
                raise RuleSecretError(f"Unknown field name in '{section}' appears to contain a secret value.")
            raise RuleFileError(f"Unknown field '{key}' in '{section}'.")


def _no_secret(value: str, field_name: str) -> str:
    if has_secret(value):
        raise RuleSecretError(f"Field '{field_name}' appears to contain a secret value.")
    return value


def _check_str(
    value: Any,
    field_name: str,
    *,
    max_len: int,
    allow_empty: bool = False,
    allow_newlines: bool = False,
) -> str:
    if not isinstance(value, str):
        raise RuleFileError(f"Field '{field_name}' must be a string.")
    if len(value) > max_len:
        raise RuleFileError(f"Field '{field_name}' exceeds {max_len} characters.")
    if _CONTROL_RE.search(value) is not None:
        raise RuleFileError(f"Field '{field_name}' contains control characters.")
    if not allow_newlines and _LINE_BREAK_RE.search(value) is not None:
        raise RuleFileError(f"Field '{field_name}' must stay on one line.")
    if not allow_empty and not value.strip():
        raise RuleFileError(f"Field '{field_name}' cannot be empty.")
    return _no_secret(value, field_name)


def _check_optional_str(
    value: Any, field_name: str, *, max_len: int = MAX_PATH_LEN
) -> str | None:
    if value is None:
        return None
    return _check_str(value, field_name, max_len=max_len)


def _check_int(value: Any, field_name: str, bounds: tuple[int, int]) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuleFileError(f"Field '{field_name}' must be an integer.")
    low, high = bounds
    if not (low <= value <= high):
        raise RuleFileError(f"Field '{field_name}' must be between {low} and {high}.")
    return value


def _check_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise RuleFileError(f"Field '{field_name}' must be true or false.")
    return value


def _check_choice(value: Any, field_name: str, choices: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in choices:
        joined = ", ".join(choices)
        raise RuleFileError(f"Field '{field_name}' must be one of: {joined}.")
    return value


def _check_str_tuple(
    value: Any, field_name: str, *, max_items: int, max_len: int
) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise RuleFileError(f"Field '{field_name}' must be a list of strings.")
    if len(value) > max_items:
        raise RuleFileError(f"Field '{field_name}' allows at most {max_items} entries.")
    return tuple(
        _check_str(item, f"{field_name}[{idx}]", max_len=max_len)
        for idx, item in enumerate(value)
    )


def _check_rel_path(value: Any, field_name: str, *, normalize_project_rel: bool = False) -> str:
    text = _check_str(value, field_name, max_len=MAX_PATH_LEN)
    if text.startswith("/") or "\\" in text:
        raise RuleFileError(f"Field '{field_name}' must be a relative POSIX path.")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise RuleFileError(f"Field '{field_name}' cannot traverse parent folders.")
    if any(part.lower() == ".git" for part in parts):
        raise RuleFileError(f"Field '{field_name}' cannot target .git.")
    if normalize_project_rel:
        return "/".join(parts) if parts else "."
    return text


def _check_cron_field(value: Any, field_name: str) -> str:
    text = _check_str(value, f"when.{field_name}", max_len=64)
    low, high = _CRON_BOUNDS[field_name]
    span = high - low + 1
    for part in text.split(","):
        if not part:
            raise RuleFileError(f"Invalid cron value in 'when.{field_name}'.")
        if "/" in part:
            if part.count("/") > 1:
                raise RuleFileError(f"Invalid cron step in 'when.{field_name}'.")
            base, step_text = part.split("/", 1)
            if not step_text.isdigit() or not (1 <= int(step_text) <= span):
                raise RuleFileError(f"Invalid cron step in 'when.{field_name}'.")
        else:
            base = part
        if base == "*":
            continue
        if "-" in base:
            if base.count("-") > 1:
                raise RuleFileError(f"Invalid cron range in 'when.{field_name}'.")
            start_text, end_text = base.split("-", 1)
            if not (start_text.isdigit() and end_text.isdigit()):
                raise RuleFileError(f"Invalid cron range in 'when.{field_name}'.")
            start, end = int(start_text), int(end_text)
            if not (low <= start <= end <= high):
                raise RuleFileError(f"Cron range out of bounds in 'when.{field_name}'.")
        elif not base.isdigit() or not (low <= int(base) <= high):
            raise RuleFileError(f"Cron value out of bounds in 'when.{field_name}'.")
    return text


def _validate_when(when: RuleWhen) -> RuleWhen:
    kind = _check_choice(when.kind, "when.kind", TRIGGER_KINDS)
    if kind == "schedule":
        zone = _check_str(when.zone, "when.zone", max_len=128)
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise RuleFileError(f"Unknown time zone '{zone}'.") from exc
        missed_policy = _check_choice(when.missed_policy, "when.missed_policy", MISSED_POLICIES)
        has_days_or_time = bool(when.days) or when.time is not None
        has_cron = any(getattr(when, field_name) is not None for field_name in _CRON_FIELDS)
        if has_days_or_time and has_cron:
            raise RuleFileError("Use either days/time or cron fields in [when], not both.")
        if has_days_or_time:
            if not when.days or when.time is None:
                raise RuleFileError("Schedule rules need both 'days' and 'time'.")
            if not isinstance(when.days, (list, tuple)):
                raise RuleFileError("Field 'when.days' must be a list of weekdays.")
            day_list = [_check_choice(day, "when.days", WEEKDAYS) for day in when.days]
            if len(day_list) != len(set(day_list)):
                raise RuleFileError("Field 'when.days' cannot contain duplicates.")
            time_text = _check_str(when.time, "when.time", max_len=5)
            if TIME_RE.fullmatch(time_text) is None:
                raise RuleFileError("Field 'when.time' must use 24-hour HH:MM format.")
            ordered_days = tuple(sorted(day_list, key=WEEKDAYS.index))
            return RuleWhen(kind="schedule", days=ordered_days, time=time_text, zone=zone, missed_policy=missed_policy)
        if not has_cron:
            raise RuleFileError("Schedule rules need days and time, or cron fields.")
        if when.minute is None or when.hour is None:
            raise RuleFileError("Cron schedule rules need both 'minute' and 'hour'.")
        return RuleWhen(
            kind="schedule",
            minute=_check_cron_field(when.minute, "minute"),
            hour=_check_cron_field(when.hour, "hour"),
            dom=_check_cron_field(when.dom if when.dom is not None else "*", "dom"),
            month=_check_cron_field(when.month if when.month is not None else "*", "month"),
            dow=_check_cron_field(when.dow if when.dow is not None else "*", "dow"),
            zone=zone,
            missed_policy=missed_policy,
        )

    if kind == "local":
        event = _check_choice(when.event, "when.event", LOCAL_EVENTS)
        branch = _check_optional_str(when.branch, "when.branch", max_len=128)
        agent = _check_optional_str(when.agent, "when.agent", max_len=64)
        if agent is not None and not is_valid_agent_id(agent):
            raise RuleFileError("Field 'when.agent' has an invalid agent ID.")
        return RuleWhen(kind="local", event=event, branch=branch, agent=agent)

    if kind == "github":
        event = _check_choice(when.event, "when.event", GITHUB_EVENTS)
        interval = _check_int(when.interval_seconds, "when.interval_seconds", GITHUB_INTERVAL_RANGE)
        labels = tuple(sorted(set(_check_str_tuple(when.labels, "when.labels", max_items=MAX_LABELS, max_len=64))))
        author_filter = _check_choice(when.author_filter, "when.author_filter", AUTHOR_FILTERS)
        branch = _check_optional_str(when.branch, "when.branch", max_len=128)
        return RuleWhen(
            kind="github",
            event=event,
            interval_seconds=interval,
            labels=labels,
            author_filter=author_filter,
            branch=branch,
        )

    scheme = _check_choice(when.scheme, "when.scheme", WEBHOOK_SCHEMES)
    accept_queued = _check_bool(when.accept_queued, "when.accept_queued")
    if not isinstance(when.filters, (list, tuple)):
        raise RuleFileError("Field 'when.filters' must be a list of filter tables.")
    if len(when.filters) > MAX_WEBHOOK_FILTERS:
        raise RuleFileError(f"Webhook rules allow at most {MAX_WEBHOOK_FILTERS} filters.")
    filters: list[WebhookFilter] = []
    for idx, item in enumerate(when.filters):
        if not isinstance(item, WebhookFilter):
            raise RuleFileError(f"Filter {idx} must be a WebhookFilter.")
        key = _check_str(item.key, f"when.filters[{idx}].key", max_len=MAX_FILTER_KEY_LEN)
        if FILTER_KEY_RE.fullmatch(key) is None:
            raise RuleFileError(f"Field 'when.filters[{idx}].key' must be a dotted JSON key.")
        op = _check_choice(item.op, f"when.filters[{idx}].op", FILTER_OPS)
        value = _check_str(item.value, f"when.filters[{idx}].value", max_len=MAX_FILTER_VALUE_LEN, allow_empty=True)
        filters.append(WebhookFilter(key=key, op=op, value=value))
    return RuleWhen(kind="webhook", scheme=scheme, accept_queued=accept_queued, filters=tuple(filters))


def _validate_step(step: RuleStep, index: int, mode: str, copy: bool) -> RuleStep:
    label = f"steps[{index}]"
    step_id = _check_str(step.id, f"{label}.id", max_len=63)
    if STEP_ID_RE.fullmatch(step_id) is None:
        raise RuleFileError(f"Field '{label}.id' has an invalid step ID.")
    kind = _check_choice(step.kind, f"{label}.kind", STEP_KINDS)
    effect = _check_choice(step.effect, f"{label}.effect", STEP_EFFECTS)
    when = _check_choice(step.when, f"{label}.when", STEP_WHEN_VALUES)
    retries = _check_int(step.retries, f"{label}.retries", STEP_RETRIES_RANGE)
    retry_from_checkpoint = _check_bool(step.retry_from_checkpoint, f"{label}.retry_from_checkpoint")
    timeout_seconds = _check_int(step.timeout_seconds, f"{label}.timeout_seconds", STEP_TIMEOUT_RANGE)

    action = _check_optional_str(step.action, f"{label}.action", max_len=32)
    prompt = _check_str(step.prompt, f"{label}.prompt", max_len=MAX_TEXT_LEN, allow_newlines=True) if step.prompt is not None else None
    command = _check_optional_str(step.command, f"{label}.command", max_len=MAX_COMMAND_LEN)
    question = _check_str(step.question, f"{label}.question", max_len=MAX_TEXT_LEN, allow_newlines=True) if step.question is not None else None
    options = _check_str_tuple(step.options, f"{label}.options", max_items=MAX_OPTIONS, max_len=200)

    if action is not None and kind != "gate":
        raise RuleFileError(f"Action '{action}' in '{step_id}' requires step kind 'gate'.")
    if effect == "external_once" and kind != "gate":
        raise RuleFileError(f"Step '{step_id}' with effect 'external_once' must use kind 'gate'.")
    if kind == "gate":
        if action is None or action not in HARD_GATED_ACTIONS:
            raise RuleFileError(f"Gate step '{step_id}' must name a hard-gated action.")
        if effect != "external_once":
            raise RuleFileError(f"Gate step '{step_id}' must use effect 'external_once'.")
    if effect == "external_once" and retries != 0:
        raise RuleFileError(f"Step '{step_id}' with effect 'external_once' cannot set retries.")
    if retry_from_checkpoint and effect != "local_copy":
        raise RuleFileError(f"Step '{step_id}' can set retry_from_checkpoint only for 'local_copy'.")
    if kind in ("ask", "notify") and effect != "read_only":
        raise RuleFileError(f"Step '{step_id}' of kind '{kind}' must use effect 'read_only'.")
    if mode == "ask" and effect == "local_copy":
        raise RuleFileError(f"Read-only rule cannot include local_copy step '{step_id}'.")
    if kind == "command" and (mode == "ask" or not copy):
        raise RuleFileError(f"Read-only rule cannot include command step '{step_id}'.")

    if kind == "agent" and prompt is None:
        raise RuleFileError(f"Agent step '{step_id}' needs a prompt.")
    if kind == "command" and command is None:
        raise RuleFileError(f"Command step '{step_id}' needs a command.")
    if kind == "ask" and question is None:
        raise RuleFileError(f"Ask step '{step_id}' needs a question.")
    if options and kind != "ask":
        raise RuleFileError(f"Options are only allowed on ask step '{step_id}'.")
    if command is not None and kind != "command":
        raise RuleFileError(f"Command field is only allowed on command step '{step_id}'.")
    if question is not None and kind != "ask":
        raise RuleFileError(f"Question field is only allowed on ask step '{step_id}'.")

    return RuleStep(
        id=step_id,
        kind=kind,
        effect=effect,
        action=action,
        prompt=prompt,
        command=command,
        question=question,
        options=options,
        when=when,
        retries=retries,
        retry_from_checkpoint=retry_from_checkpoint,
        timeout_seconds=timeout_seconds,
    )


def validate_rule(spec: RuleSpec, *, expected_slug: str | None = None) -> RuleSpec:
    """Validate and normalize a RuleSpec, enforcing caps, hard gates, bounds, and secret checks."""
    if not isinstance(spec, RuleSpec):
        raise RuleFileError("Expected a RuleSpec.")
    if isinstance(spec.schema, bool) or spec.schema != SCHEMA_VERSION:
        raise RuleFileError(f"Unsupported rule schema; expected {SCHEMA_VERSION}.")
    if not is_valid_slug(spec.id):
        raise RuleFileError("Field 'id' must match a valid rule slug.")
    _no_secret(spec.id, "id")
    if expected_slug is not None and spec.id != expected_slug:
        raise RuleFileError("Rule 'id' does not match file name.")
    name = _check_str(spec.name, "name", max_len=MAX_NAME_LEN)
    sentence = _check_str(spec.sentence, "sentence", max_len=MAX_SENTENCE_LEN, allow_empty=True, allow_newlines=True)

    when = _validate_when(spec.when)
    where = RuleWhere(
        project_rel=_check_rel_path(spec.where.project_rel, "where.project_rel", normalize_project_rel=True),
        session=_check_choice(spec.where.session, "where.session", SESSION_POLICIES),
        copy=_check_bool(spec.where.copy, "where.copy"),
    )
    who_agent = _check_str(spec.who.agent, "who.agent", max_len=64)
    if not is_valid_agent_id(who_agent):
        raise RuleFileError("Field 'who.agent' has an invalid agent ID.")
    who_model = _check_str(spec.who.model, "who.model", max_len=MAX_MODEL_LEN)
    who_effort = _check_str(spec.who.effort, "who.effort", max_len=24)
    if not is_effort(who_effort):
        raise RuleFileError("Field 'who.effort' has an invalid effort value.")
    who = RuleWho(agent=who_agent, model=who_model, effort=who_effort)

    mode = _check_choice(spec.may_do.mode, "may_do.mode", RULE_MODES)
    if mode != "ask" and not where.copy:
        raise RuleFileError("Rules that can edit or run commands must use their own copy.")
    commands = _check_str_tuple(spec.may_do.commands, "may_do.commands", max_items=MAX_COMMANDS, max_len=MAX_COMMAND_LEN)
    raw_paths = _check_str_tuple(spec.may_do.paths, "may_do.paths", max_items=MAX_PATHS, max_len=MAX_PATH_LEN)
    paths = tuple(_check_rel_path(item, f"may_do.paths[{idx}]") for idx, item in enumerate(raw_paths))
    may_do = RuleMayDo(mode=mode, commands=commands, paths=paths)

    stop = RuleStop(
        max_minutes=_check_int(spec.stop.max_minutes, "stop.max_minutes", MAX_MINUTES_RANGE),
        max_tokens=_check_int(spec.stop.max_tokens, "stop.max_tokens", MAX_TOKENS_RANGE),
        max_runs_per_day=_check_int(spec.stop.max_runs_per_day, "stop.max_runs_per_day", MAX_RUNS_PER_DAY_RANGE),
        max_consecutive_failures=_check_int(
            spec.stop.max_consecutive_failures,
            "stop.max_consecutive_failures",
            MAX_CONSECUTIVE_FAILURES_RANGE,
        ),
    )

    if not isinstance(spec.steps, (list, tuple)):
        raise RuleFileError("Section 'steps' must be a list of step tables.")
    if not spec.steps:
        raise RuleFileError("Rule must define at least one step.")
    if len(spec.steps) > MAX_STEPS:
        raise RuleFileError(f"Rule cannot have more than {MAX_STEPS} steps.")
    seen_ids: set[str] = set()
    steps: list[RuleStep] = []
    for idx, step in enumerate(spec.steps):
        if not isinstance(step, RuleStep):
            raise RuleFileError(f"Step {idx} must be a RuleStep.")
        clean = _validate_step(step, idx, mode, where.copy)
        if clean.id in seen_ids:
            raise RuleFileError(f"Duplicate step id '{clean.id}'.")
        seen_ids.add(clean.id)
        steps.append(clean)

    return RuleSpec(
        schema=SCHEMA_VERSION,
        id=spec.id,
        name=name,
        sentence=sentence,
        when=when,
        where=where,
        who=who,
        may_do=may_do,
        stop=stop,
        steps=tuple(steps),
    )


# ------------------------------------------------------------------ dict and TOML parsing


def rule_from_dict(data: Mapping[str, Any], *, expected_slug: str | None = None) -> RuleSpec:
    """Convert a parsed mapping (from TOML or JSON) into a validated RuleSpec."""
    _check_keys(data, _ROOT_KEYS, "root")
    schema = data.get("schema", SCHEMA_VERSION)
    if "id" not in data or "name" not in data:
        raise RuleFileError("Rule must include 'id' and 'name'.")
    if "when" not in data:
        raise RuleFileError("Rule must include a [when] section.")
    if "steps" not in data:
        raise RuleFileError("Rule must include at least one [[steps]] entry.")

    raw_when = data["when"]
    if not isinstance(raw_when, Mapping):
        raise RuleFileError("Section 'when' must be a table.")
    kind = raw_when.get("kind")
    if not isinstance(kind, str) or kind not in TRIGGER_KINDS:
        raise RuleFileError(f"Field 'when.kind' must be one of: {', '.join(TRIGGER_KINDS)}.")
    _check_keys(raw_when, _WHEN_KEYS[kind], "when")
    filters: tuple[WebhookFilter, ...] = ()
    if kind == "webhook" and "filters" in raw_when:
        raw_filters = raw_when["filters"]
        if not isinstance(raw_filters, list):
            raise RuleFileError("Field 'when.filters' must be a list of filter tables.")
        parsed_filters: list[WebhookFilter] = []
        for idx, item in enumerate(raw_filters):
            _check_keys(item, _FILTER_KEYS, f"when.filters[{idx}]")
            if not all(field_name in item for field_name in ("key", "op", "value")):
                raise RuleFileError(f"Filter {idx} must include 'key', 'op', and 'value'.")
            parsed_filters.append(WebhookFilter(key=item["key"], op=item["op"], value=item["value"]))
        filters = tuple(parsed_filters)
    raw_days = raw_when.get("days", ())
    if not isinstance(raw_days, (list, tuple)):
        raise RuleFileError("Field 'when.days' must be a list of weekdays.")
    raw_labels = raw_when.get("labels", ())
    if not isinstance(raw_labels, (list, tuple)):
        raise RuleFileError("Field 'when.labels' must be a list of strings.")
    when = RuleWhen(
        kind=kind,
        days=tuple(raw_days),
        time=raw_when.get("time"),
        minute=raw_when.get("minute"),
        hour=raw_when.get("hour"),
        dom=raw_when.get("dom"),
        month=raw_when.get("month"),
        dow=raw_when.get("dow"),
        zone=raw_when.get("zone"),
        missed_policy=raw_when.get("missed_policy", "once"),
        event=raw_when.get("event"),
        branch=raw_when.get("branch"),
        agent=raw_when.get("agent"),
        interval_seconds=raw_when.get("interval_seconds", DEFAULT_GITHUB_INTERVAL),
        labels=tuple(raw_labels),
        author_filter=raw_when.get("author_filter", "any"),
        scheme=raw_when.get("scheme", "hmac_v1"),
        accept_queued=raw_when.get("accept_queued", False),
        filters=filters,
    )

    raw_where = data.get("where", {})
    _check_keys(raw_where, _WHERE_KEYS, "where")
    where = RuleWhere(
        project_rel=raw_where.get("project_rel", "."),
        session=raw_where.get("session", "new"),
        copy=raw_where.get("copy", True),
    )

    raw_who = data.get("who", {})
    _check_keys(raw_who, _WHO_KEYS, "who")
    who = RuleWho(
        agent=raw_who.get("agent", "local"),
        model=raw_who.get("model", "default"),
        effort=raw_who.get("effort", "medium"),
    )

    raw_may_do = data.get("may_do", {})
    _check_keys(raw_may_do, _MAY_DO_KEYS, "may_do")
    raw_commands = raw_may_do.get("commands", ())
    raw_paths = raw_may_do.get("paths", ())
    if not isinstance(raw_commands, (list, tuple)) or not isinstance(raw_paths, (list, tuple)):
        raise RuleFileError("Fields 'may_do.commands' and 'may_do.paths' must be lists.")
    may_do = RuleMayDo(
        mode=raw_may_do.get("mode", "agent"),
        commands=tuple(raw_commands),
        paths=tuple(raw_paths),
    )

    raw_stop = data.get("stop", {})
    _check_keys(raw_stop, _STOP_KEYS, "stop")
    stop = RuleStop(
        max_minutes=raw_stop.get("max_minutes", DEFAULT_MAX_MINUTES),
        max_tokens=raw_stop.get("max_tokens", DEFAULT_MAX_TOKENS),
        max_runs_per_day=raw_stop.get("max_runs_per_day", DEFAULT_MAX_RUNS_PER_DAY),
        max_consecutive_failures=raw_stop.get("max_consecutive_failures", DEFAULT_MAX_CONSECUTIVE_FAILURES),
    )

    raw_steps = data["steps"]
    if not isinstance(raw_steps, list):
        raise RuleFileError("Section 'steps' must be a list of step tables.")
    steps: list[RuleStep] = []
    for idx, item in enumerate(raw_steps):
        _check_keys(item, _STEP_KEYS, f"steps[{idx}]")
        if not all(field_name in item for field_name in ("id", "kind", "effect")):
            raise RuleFileError(f"Step {idx} must include 'id', 'kind', and 'effect'.")
        raw_options = item.get("options", ())
        if not isinstance(raw_options, (list, tuple)):
            raise RuleFileError(f"Field 'steps[{idx}].options' must be a list of strings.")
        steps.append(
            RuleStep(
                id=item["id"],
                kind=item["kind"],
                effect=item["effect"],
                action=item.get("action"),
                prompt=item.get("prompt"),
                command=item.get("command"),
                question=item.get("question"),
                options=tuple(raw_options),
                when=item.get("when", "always"),
                retries=item.get("retries", 0),
                retry_from_checkpoint=item.get("retry_from_checkpoint", False),
                timeout_seconds=item.get("timeout_seconds", DEFAULT_STEP_TIMEOUT),
            )
        )

    spec = RuleSpec(
        schema=schema,
        id=data["id"],
        name=data["name"],
        sentence=data.get("sentence", ""),
        when=when,
        where=where,
        who=who,
        may_do=may_do,
        stop=stop,
        steps=tuple(steps),
    )
    return validate_rule(spec, expected_slug=expected_slug)


def _toml_comments(text: str) -> list[str]:
    """Extracts comment bodies outside TOML strings so secret checks cover comments without hitting numeric fields."""
    comments: list[str] = []
    mode = "normal"
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if mode == "normal":
            if text.startswith('"""', index):
                mode = "multi_basic"
                index += 3
            elif text.startswith("'''", index):
                mode = "multi_literal"
                index += 3
            elif char == '"':
                mode = "basic"
                index += 1
            elif char == "'":
                mode = "literal"
                index += 1
            elif char == "#":
                end = text.find("\n", index + 1)
                if end < 0:
                    comments.append(text[index + 1 :])
                    break
                comments.append(text[index + 1 : end])
                index = end + 1
            else:
                index += 1
        elif mode == "basic":
            if char == "\\":
                index += 2
            elif char in ('"', "\n"):
                mode = "normal"
                index += 1
            else:
                index += 1
        elif mode == "literal":
            if char in ("'", "\n"):
                mode = "normal"
            index += 1
        elif mode == "multi_basic":
            if char == "\\":
                index += 2
            elif text.startswith('"""', index):
                while index < length and text[index] == '"':
                    index += 1
                mode = "normal"
            else:
                index += 1
        else:  # multi_literal
            if text.startswith("'''", index):
                while index < length and text[index] == "'":
                    index += 1
                mode = "normal"
            else:
                index += 1
    return comments


def parse_rule_toml(text: str, *, expected_slug: str | None = None) -> RuleSpec:
    """Parse and validate a rule TOML document using stdlib `tomllib`."""
    if not isinstance(text, str):
        raise RuleFileError("Rule TOML must be text.")
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise RuleFileError("Rule file is too large.")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        line = getattr(exc, "lineno", None)
        where = f" at line {line}" if isinstance(line, int) else ""
        raise RuleFileError(f"Could not parse rule TOML{where}.") from None
    for comment in _toml_comments(text):
        _no_secret(comment, "comment")
    if "schema" not in data:
        raise RuleFileError(f"Rule file must set schema = {SCHEMA_VERSION}.")
    return rule_from_dict(data, expected_slug=expected_slug)


# ------------------------------------------------------------------ canonical TOML writer


def _toml_str(value: str) -> str:
    pieces: list[str] = ['"']
    for char in value:
        escaped = _TOML_ESCAPES.get(char)
        if escaped is not None:
            pieces.append(escaped)
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            pieces.append(f"\\u{ord(char):04x}")
        else:
            pieces.append(char)
    pieces.append('"')
    return "".join(pieces)


def _toml_bool(value: bool) -> str:
    return "true" if value else "false"


def _toml_list(values: tuple[str, ...]) -> str:
    return "[" + ", ".join(_toml_str(value) for value in values) + "]"


def format_rule_toml(spec: RuleSpec) -> str:
    """Validate and render a RuleSpec into canonical TOML with fixed key order and quoted strings."""
    clean = validate_rule(spec)
    blocks: list[str] = [
        "\n".join(
            [
                f"schema = {clean.schema}",
                f"id = {_toml_str(clean.id)}",
                f"name = {_toml_str(clean.name)}",
                f"sentence = {_toml_str(clean.sentence)}",
            ]
        )
    ]

    when = clean.when
    when_lines = ["[when]", f"kind = {_toml_str(when.kind)}"]
    if when.kind == "schedule":
        if when.time is not None:
            when_lines.append(f"days = {_toml_list(when.days)}")
            when_lines.append(f"time = {_toml_str(when.time)}")
        else:
            for field_name in _CRON_FIELDS:
                when_lines.append(f"{field_name} = {_toml_str(getattr(when, field_name))}")
        when_lines.append(f"zone = {_toml_str(when.zone or '')}")
        when_lines.append(f"missed_policy = {_toml_str(when.missed_policy)}")
    elif when.kind == "local":
        when_lines.append(f"event = {_toml_str(when.event or '')}")
        if when.branch is not None:
            when_lines.append(f"branch = {_toml_str(when.branch)}")
        if when.agent is not None:
            when_lines.append(f"agent = {_toml_str(when.agent)}")
    elif when.kind == "github":
        when_lines.append(f"event = {_toml_str(when.event or '')}")
        when_lines.append(f"interval_seconds = {when.interval_seconds}")
        when_lines.append(f"labels = {_toml_list(when.labels)}")
        when_lines.append(f"author_filter = {_toml_str(when.author_filter)}")
        if when.branch is not None:
            when_lines.append(f"branch = {_toml_str(when.branch)}")
    else:
        when_lines.append(f"scheme = {_toml_str(when.scheme)}")
        when_lines.append(f"accept_queued = {_toml_bool(when.accept_queued)}")
    blocks.append("\n".join(when_lines))

    for item in when.filters:
        blocks.append(
            "\n".join(
                [
                    "[[when.filters]]",
                    f"key = {_toml_str(item.key)}",
                    f"op = {_toml_str(item.op)}",
                    f"value = {_toml_str(item.value)}",
                ]
            )
        )

    blocks.append(
        "\n".join(
            [
                "[where]",
                f"project_rel = {_toml_str(clean.where.project_rel)}",
                f"session = {_toml_str(clean.where.session)}",
                f"copy = {_toml_bool(clean.where.copy)}",
            ]
        )
    )
    blocks.append(
        "\n".join(
            [
                "[who]",
                f"agent = {_toml_str(clean.who.agent)}",
                f"model = {_toml_str(clean.who.model)}",
                f"effort = {_toml_str(clean.who.effort)}",
            ]
        )
    )
    blocks.append(
        "\n".join(
            [
                "[may_do]",
                f"mode = {_toml_str(clean.may_do.mode)}",
                f"commands = {_toml_list(clean.may_do.commands)}",
                f"paths = {_toml_list(clean.may_do.paths)}",
            ]
        )
    )
    blocks.append(
        "\n".join(
            [
                "[stop]",
                f"max_minutes = {clean.stop.max_minutes}",
                f"max_tokens = {clean.stop.max_tokens}",
                f"max_runs_per_day = {clean.stop.max_runs_per_day}",
                f"max_consecutive_failures = {clean.stop.max_consecutive_failures}",
            ]
        )
    )

    for step in clean.steps:
        step_lines = [
            "[[steps]]",
            f"id = {_toml_str(step.id)}",
            f"kind = {_toml_str(step.kind)}",
            f"effect = {_toml_str(step.effect)}",
        ]
        if step.action is not None:
            step_lines.append(f"action = {_toml_str(step.action)}")
        if step.prompt is not None:
            step_lines.append(f"prompt = {_toml_str(step.prompt)}")
        if step.command is not None:
            step_lines.append(f"command = {_toml_str(step.command)}")
        if step.question is not None:
            step_lines.append(f"question = {_toml_str(step.question)}")
        if step.options:
            step_lines.append(f"options = {_toml_list(step.options)}")
        if step.when != "always":
            step_lines.append(f"when = {_toml_str(step.when)}")
        if step.retries:
            step_lines.append(f"retries = {step.retries}")
        if step.retry_from_checkpoint:
            step_lines.append("retry_from_checkpoint = true")
        if step.kind in ("agent", "command") or step.timeout_seconds != DEFAULT_STEP_TIMEOUT:
            step_lines.append(f"timeout_seconds = {step.timeout_seconds}")
        blocks.append("\n".join(step_lines))

    return "\n\n".join(blocks) + "\n"
