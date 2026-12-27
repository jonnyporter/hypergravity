"""Triggers for rules: 30 s wall-clock loop, local events, GitHub `gh` polling, and relay web messages.

All webhook payloads are decrypted from HookBox v1 envelopes (matching `relay/src/hooks.ts`),
verified with constant-time HMAC-SHA256 before deduplication, checked for event timestamp age,
filtered on dotted JSON keys, scrubbed, and coalesced over 60 s windows before starting a run.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import aiosqlite
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import git_run, git_work, i18n, words
from .config import decode_key
from .engine import Engine, EngineProblem
from .files.hiding import without_secrets
from .files.net import get_global_values
from .files.spots import Refused
from .files.where import bring_keys
from .git_run import GitProblem
from .git_work import _main_branch, tip_of
from .hosts.base import (
    HostAuthError,
    HostProblem,
    HostStatus,
    clean_host_text,
    clean_url,
    cli_installed,
    is_auth_error,
    parse_auth_accounts,
    parse_json,
    repo_slug,
)
from .hosts.github import _checks_from_rollup
from .noise import KEY, TAG, NoiseError, agree, public
from .outcomes import load_project_values
from .projects import Projects
from .rules_file import GITHUB_INTERVAL_RANGE, RuleFileError, RuleSpec, WebhookFilter
from .rules_runner import (
    RuleAlert,
    RuleBudgetError,
    RuleDiskFullError,
    RulePausedError,
    RuleRunConflictError,
    RuleRunnerError,
    RulesRunner,
)
from .rules_schedule import (
    MISSED_ONCE_NOTE,
    MISSED_SKIPPED_NOTE,
    evaluate_schedule,
    format_utc,
)
from .rules_store import (
    DEFAULT_BATCH_LIMIT,
    DEFAULT_FLUSH_WINDOW_SECONDS,
    RulesStore,
    read_rule_toml,
)
from .tools import WorkspaceSecurityError, command_profile

if TYPE_CHECKING:
    from .pacing import Pacer
    from .relay import Relay
    from .work_checks import WorkChecker
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

POLL_SECONDS = 30.0
MIN_GITHUB_INTERVAL_SECONDS = GITHUB_INTERVAL_RANGE[0]
MAX_GITHUB_INTERVAL_SECONDS = GITHUB_INTERVAL_RANGE[1]

HOOK_BOX_VERSION = 1
HOOK_BOX_AAD_PREFIX = b"HG3H\x01"
HOOK_BOX_INFO_PREFIX = b"HG3 hook v1:"
_ZERO_NONCE = bytes(12)

MAX_HOOK_BODY_BYTES = 64 * 1024
MAX_DELIVERY_ID_CHARS = 128
MAX_CONCURRENT_HOOK_TASKS = 64
HMAC_MAX_AGE_SECONDS = 300
GITHUB_MAX_AGE_SECONDS = 3600
QUEUED_MAX_AGE_SECONDS = 86400
FUTURE_SKEW_SECONDS = 300
MAX_WEBHOOK_SUMMARY_BYTES = 4 * 1024
MAX_GITHUB_SEEN = 200
MAX_OVERFLOW_MARKERS = 5000
BODY_EXCERPT_CHARS = 280
PROJECT_CHECK_TIMEOUT_SECONDS = 300.0
BATCH_DEFER_SECONDS = 60
_DELETE_CHUNK_SIZE = 400

_HOOK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DELIVERY_ID_RE = re.compile(rf"^[\x21-\x7e]{{1,{MAX_DELIVERY_ID_CHARS}}}$")
_TIMESTAMP_RE = re.compile(r"^\d{1,12}$")
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HANDLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")

_GH_ISSUE_FIELDS = "number,title,state,labels,url,body,author,createdAt,updatedAt"
_GH_PR_FIELDS = (
    "number,url,title,body,state,isDraft,mergeable,reviewDecision,"
    "statusCheckRollup,headRefName,baseRefName,headRefOid,author,labels,createdAt,updatedAt"
)
_COLLABORATOR_ASSOCS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
_NON_COLLABORATOR_ASSOCS = frozenset(
    {"NONE", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "CONTRIBUTOR", "MANNEQUIN"}
)

GhRunner = Callable[[list[str], str], Awaitable[tuple[int, str, str]]]
TipOfFn = Callable[[str, str], Awaitable[str | None]]
MainBranchFn = Callable[[str], Awaitable[str | None]]
ProjectChecksFn = Callable[[str, str, str], Awaitable[list[dict[str, Any]]]]
RepoSlugFn = Callable[[str], Awaitable[str | None]]


@dataclass(frozen=True)
class HookEnvelope:
    hook_id: str
    delivery_id: str
    received_at: str
    headers: dict[str, str]
    body: bytes


@dataclass(frozen=True)
class HookOutcome:
    accepted: bool
    status: str
    rule_id: str | None = None
    event_id: str | None = None


@dataclass
class TickReport:
    skipped_paused: bool = False
    schedule_triggered: list[str] = field(default_factory=list)
    schedule_skipped: list[str] = field(default_factory=list)
    local_triggered: list[str] = field(default_factory=list)
    local_checked: list[str] = field(default_factory=list)
    github_enqueued: int = 0
    flushed_rules: list[str] = field(default_factory=list)
    paused_rules: list[str] = field(default_factory=list)


def _as_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _parse_timestamp_seconds(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        if not (0 <= raw < 10**12):
            return None
        return int(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if _TIMESTAMP_RE.fullmatch(text):
            return int(text)
        dt = _parse_iso_utc(text)
        if dt is not None:
            return int(dt.timestamp())
    return None


def _coerce_mac_private_key(mac_key: str | bytes | X25519PrivateKey) -> X25519PrivateKey:
    if isinstance(mac_key, X25519PrivateKey):
        return mac_key
    raw = decode_key(mac_key) if isinstance(mac_key, str) else mac_key
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != KEY:
        raise NoiseError("Host private key must be 32 bytes.")
    return X25519PrivateKey.from_private_bytes(bytes(raw))


def open_hook_box(
    box: str,
    *,
    mac_key: str | bytes | X25519PrivateKey,
    outer_delivery_id: str | None = None,
) -> HookEnvelope:
    """Decrypt and validate a HookBox v1 sealed envelope produced by `relay/src/hooks.ts`."""
    if not isinstance(box, str) or not box or "=" in box:
        raise NoiseError("Invalid hook box encoding.")
    try:
        raw = base64.urlsafe_b64decode(box + "=" * (-len(box) % 4))
    except ValueError as exc:
        raise NoiseError("Invalid hook box base64.") from exc
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != box:
        raise NoiseError("Non-canonical hook box encoding.")
    if len(raw) < 1 + KEY + TAG or raw[0] != HOOK_BOX_VERSION:
        raise NoiseError("Invalid hook box header.")

    epk = raw[1 : 1 + KEY]
    ciphertext = raw[1 + KEY :]
    mac_priv = _coerce_mac_private_key(mac_key)
    mac_pub = public(mac_priv)
    shared = agree(mac_priv, epk)
    if not any(shared):
        raise NoiseError("Invalid X25519 shared secret.")
    key = HKDF(
        algorithm=hashes.SHA256(),
        length=KEY,
        salt=epk,
        info=HOOK_BOX_INFO_PREFIX + mac_pub,
    ).derive(shared)
    aad = HOOK_BOX_AAD_PREFIX + epk
    try:
        plaintext = AESGCM(key).decrypt(_ZERO_NONCE, ciphertext, aad)
    except InvalidTag as exc:
        raise NoiseError("Could not decrypt hook box.") from exc

    try:
        data = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise NoiseError("Invalid hook envelope JSON.") from exc
    if not isinstance(data, dict):
        raise NoiseError("Hook envelope must be a JSON object.")

    hook_id = data.get("hook_id")
    delivery_id = data.get("delivery_id")
    received_at = data.get("received_at")
    raw_headers = data.get("headers")
    body_b64 = data.get("body_b64")

    if not isinstance(hook_id, str) or _HOOK_ID_RE.fullmatch(hook_id) is None:
        raise NoiseError("Invalid hook_id in envelope.")
    if not isinstance(delivery_id, str) or _DELIVERY_ID_RE.fullmatch(delivery_id) is None:
        raise NoiseError("Invalid delivery_id in envelope.")
    if outer_delivery_id is not None and delivery_id != outer_delivery_id:
        raise NoiseError("Envelope delivery_id does not match outer frame.")
    if not isinstance(received_at, str) or not received_at.strip():
        raise NoiseError("Missing received_at in envelope.")
    if not isinstance(raw_headers, dict):
        raise NoiseError("Invalid headers in envelope.")
    if not isinstance(body_b64, str):
        raise NoiseError("Invalid body_b64 in envelope.")

    try:
        body = base64.b64decode(body_b64, validate=True) if body_b64 else b""
    except ValueError as exc:
        raise NoiseError("Invalid body_b64 encoding.") from exc
    if len(body) > MAX_HOOK_BODY_BYTES:
        raise NoiseError("Hook body exceeds 64 KB limit.")

    headers: dict[str, str] = {}
    for k, v in raw_headers.items():
        if isinstance(k, str) and isinstance(v, str):
            clean_key = k.strip().lower()
            clean_val = _CONTROL_RE.sub("", v).strip()
            if clean_key and clean_val:
                headers[clean_key] = clean_val

    return HookEnvelope(
        hook_id=hook_id,
        delivery_id=delivery_id,
        received_at=received_at.strip(),
        headers=headers,
        body=body,
    )


def _extract_sig_hex(header_value: str | None) -> str | None:
    if not isinstance(header_value, str):
        return None
    text = header_value.strip()
    if not text.startswith("sha256="):
        return None
    digest = text[len("sha256=") :]
    if _HEX64_RE.fullmatch(digest) is None:
        return None
    return digest.lower()


def extract_github_event_timestamp(payload: Mapping[str, Any]) -> int | None:
    """Return the most event-specific valid timestamp from a GitHub webhook payload."""
    nested_candidates: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("comment", ("updated_at", "created_at")),
        ("review", ("submitted_at",)),
        ("check_run", ("completed_at", "started_at")),
        ("workflow_run", ("updated_at", "created_at")),
        ("deployment_status", ("updated_at", "created_at")),
        ("release", ("published_at", "created_at")),
        ("head_commit", ("timestamp",)),
        ("pull_request", ("updated_at", "created_at")),
        ("issue", ("updated_at", "created_at")),
    )
    for obj_key, fields in nested_candidates:
        obj = payload.get(obj_key)
        if isinstance(obj, Mapping):
            for field_name in fields:
                ts = _parse_timestamp_seconds(obj.get(field_name))
                if ts is not None:
                    return ts
    for field_name in ("timestamp", "updated_at", "created_at", "pushed_at"):
        ts = _parse_timestamp_seconds(payload.get(field_name))
        if ts is not None:
            return ts
    repo = payload.get("repository")
    if isinstance(repo, Mapping):
        return _parse_timestamp_seconds(repo.get("pushed_at"))
    return None


def verify_webhook_envelope(
    envelope: HookEnvelope,
    *,
    scheme: str,
    secret: str,
    accept_queued: bool,
    now: datetime,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify delivery header match, HMAC-SHA256 signature, and scheme-specific timestamp age."""
    now_sec = int(_as_utc(now).timestamp())
    headers = envelope.headers
    secret_bytes = secret.encode("utf-8")

    if scheme == "hmac_v1":
        hdr_delivery = headers.get("x-hypergravity-delivery")
        if hdr_delivery != envelope.delivery_id or "x-github-delivery" in headers:
            return False, "delivery_mismatch", None
        ts_raw = headers.get("x-hypergravity-timestamp")
        if not ts_raw or _TIMESTAMP_RE.fullmatch(ts_raw) is None:
            return False, "stale_timestamp", None
        ts_sec = int(ts_raw)
        sig_hex = _extract_sig_hex(
            headers.get("x-hypergravity-signature-256") or headers.get("x-hypergravity-signature")
        )
        if sig_hex is None:
            return False, "bad_signature", None
        # Bind delivery_id into the signed payload so a captured signature cannot be replayed under a fresh ID.
        signed = f"{ts_raw}.{envelope.delivery_id}.".encode("utf-8") + envelope.body
        expected = hmac.new(secret_bytes, signed, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig_hex):
            return False, "bad_signature", None
        max_age = QUEUED_MAX_AGE_SECONDS if accept_queued else HMAC_MAX_AGE_SECONDS
        if now_sec - ts_sec > max_age or ts_sec - now_sec > FUTURE_SKEW_SECONDS:
            return False, "stale_timestamp", None
        received_dt = _parse_iso_utc(envelope.received_at)
        if received_dt is not None and abs(int(received_dt.timestamp()) - ts_sec) > HMAC_MAX_AGE_SECONDS:
            return False, "stale_timestamp", None
        parsed_json: dict[str, Any] | None = None
        if envelope.body:
            try:
                loaded = json.loads(envelope.body.decode("utf-8"))
                if isinstance(loaded, dict):
                    parsed_json = loaded
            except (UnicodeDecodeError, ValueError):
                parsed_json = None
        return True, "ok", parsed_json

    if scheme == "github":
        hdr_delivery = headers.get("x-github-delivery")
        if hdr_delivery != envelope.delivery_id or "x-hypergravity-delivery" in headers:
            return False, "delivery_mismatch", None
        sig_hex = _extract_sig_hex(headers.get("x-hub-signature-256"))
        if sig_hex is None:
            return False, "bad_signature", None
        expected = hmac.new(secret_bytes, envelope.body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig_hex):
            return False, "bad_signature", None
        try:
            loaded = json.loads(envelope.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return False, "invalid_json", None
        if not isinstance(loaded, dict):
            return False, "invalid_json", None
        event_ts = extract_github_event_timestamp(loaded)
        if event_ts is None:
            return False, "missing_timestamp", None
        max_age = QUEUED_MAX_AGE_SECONDS if accept_queued else GITHUB_MAX_AGE_SECONDS
        if now_sec - event_ts > max_age or event_ts - now_sec > FUTURE_SKEW_SECONDS:
            return False, "stale_timestamp", None
        return True, "ok", loaded

    return False, "unsupported_scheme", None


def _lookup_dotted(payload: Mapping[str, Any], dotted_key: str) -> Any:
    current: Any = payload
    for part in dotted_key.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


def _scalar_to_str(value: Any) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    return None


def match_webhook_filters(
    payload: Mapping[str, Any] | None, filters: Sequence[WebhookFilter]
) -> bool:
    """Evaluate up to 10 dotted-key `eq`/`prefix`/`contains` predicates against a JSON dict."""
    if not filters:
        return True
    if not isinstance(payload, Mapping):
        return False
    for rule_filter in filters:
        actual = _scalar_to_str(_lookup_dotted(payload, rule_filter.key))
        if actual is None:
            return False
        if rule_filter.op == "eq":
            if actual != rule_filter.value:
                return False
        elif rule_filter.op == "prefix":
            if not actual.startswith(rule_filter.value):
                return False
        elif rule_filter.op == "contains":
            if rule_filter.value not in actual:
                return False
        else:
            return False
    return True


def _scrub_plain(text: str, extra_values: Any = None) -> str:
    cleaned = extra_values.out_of(text) if extra_values is not None else text
    global_values = get_global_values()
    if global_values is not None:
        cleaned = global_values.out_of(cleaned)
    return without_secrets(cleaned)


def _scrub_keys(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {_scrub_plain(str(k)): _scrub_keys(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_keys(item) for item in value]
    return value


def _bounded_webhook_summary(
    envelope: HookEnvelope, scheme: str, payload: Mapping[str, Any] | None
) -> dict[str, Any]:
    event_name = envelope.headers.get(
        "x-github-event" if scheme == "github" else "x-hypergravity-event", ""
    )
    summary: dict[str, Any] = {
        "delivery_id": envelope.delivery_id,
        "scheme": scheme,
        "received_at": envelope.received_at,
    }
    if event_name:
        summary["event"] = clean_host_text(_scrub_plain(event_name), limit=64, single_line=True)
    if payload is not None:
        # Scrub serialized JSON so key-named secrets (e.g. {"password": "..."}) keep their key context.
        raw_json = json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":"))
        scrubbed_json = _scrub_plain(raw_json)
        try:
            parsed = json.loads(scrubbed_json)
            cleaned = _scrub_keys(parsed)
            encoded = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))
        except ValueError:
            cleaned = None
            encoded = scrubbed_json
        if cleaned is not None and len(encoded.encode("utf-8")) <= MAX_WEBHOOK_SUMMARY_BYTES:
            summary["payload"] = cleaned
        else:
            summary["payload_excerpt"] = clean_host_text(encoded, limit=MAX_WEBHOOK_SUMMARY_BYTES // 2)
            summary["truncated"] = True
    elif envelope.body:
        text = envelope.body.decode("utf-8", errors="replace")
        summary["body_excerpt"] = clean_host_text(_scrub_plain(text), limit=BODY_EXCERPT_CHARS)
    return summary


def _parse_overflow_marker(raw_json: str) -> int | None:
    try:
        loaded = json.loads(raw_json)
    except ValueError:
        return None
    if (
        isinstance(loaded, dict)
        and len(loaded) == 1
        and isinstance(loaded.get("overflow_count"), int)
        and not isinstance(loaded.get("overflow_count"), bool)
        and loaded["overflow_count"] > 0
    ):
        return int(loaded["overflow_count"])
    return None


def _is_valid_git_ref(ref: str) -> bool:
    return bool(ref) and not ref.startswith("-") and not any(ch.isspace() or ch == "\0" for ch in ref)


async def _cleanup_temp_worktree(
    canonical: str, temp_dir: tempfile.TemporaryDirectory[str]
) -> None:
    """Force-remove a detached temporary worktree, shielding cleanup from cancellation."""
    temp_path = os.path.join(temp_dir.name, "tree")

    async def _clean() -> None:
        removed = await git_run.ask(canonical, "worktree", "remove", "--force", temp_path)
        temp_dir.cleanup()
        if removed is None:
            await git_run.ask(canonical, "worktree", "prune")

    task = asyncio.create_task(_clean())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
            if task.done():
                break
    if cancelled:
        raise asyncio.CancelledError


def _parse_limit_cursor(raw: str | None) -> tuple[str | None, str | None, float | None]:
    """Return `(fired_reset_iso, waiting_for_iso, waiting_seen_at)` from `rules_state.last_cursor`."""
    if not raw:
        return None, None, None
    text = raw.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            return None, None, None
        if isinstance(data, dict):
            fired = data.get("fired_reset")
            waiting = data.get("waiting_for")
            seen_at = data.get("seen_at")
            return (
                fired if isinstance(fired, str) else None,
                waiting if isinstance(waiting, str) else None,
                float(seen_at) if isinstance(seen_at, (int, float)) and not isinstance(seen_at, bool) else None,
            )
    ts = _parse_timestamp_seconds(text)
    if ts is not None:
        return format_utc(datetime.fromtimestamp(ts, UTC)), None, None
    return None, None, None


def _parse_tip_cursor(raw: str | None) -> tuple[str | None, str | None]:
    if not raw:
        return None, None
    if ":" in raw:
        branch, tip = raw.rsplit(":", 1)
        return (branch or None), (tip or None)
    return None, raw


def _parse_gh_cursor(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {"at": None, "seen_ids": [], "seen_labels": {}, "seen_failed": {}}
    text = raw.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            at_val = data.get("at")
            seen_ids = data.get("seen_ids")
            seen_labels = data.get("seen_labels")
            seen_failed = data.get("seen_failed")
            return {
                "at": at_val if isinstance(at_val, str) else None,
                "seen_ids": [str(x) for x in seen_ids[-MAX_GITHUB_SEEN:]] if isinstance(seen_ids, list) else [],
                "seen_labels": (
                    {str(k): [str(lbl) for lbl in v] for k, v in list(seen_labels.items())[-MAX_GITHUB_SEEN:] if isinstance(v, list)}
                    if isinstance(seen_labels, dict)
                    else {}
                ),
                "seen_failed": (
                    {str(k): str(v) for k, v in list(seen_failed.items())[-MAX_GITHUB_SEEN:]}
                    if isinstance(seen_failed, dict)
                    else {}
                ),
            }
    return {"at": text, "seen_ids": [], "seen_labels": {}, "seen_failed": {}}


def _dump_gh_cursor(cursor: Mapping[str, Any]) -> str:
    seen_ids = list(cursor.get("seen_ids") or ())[-MAX_GITHUB_SEEN:]
    seen_labels = dict(list((cursor.get("seen_labels") or {}).items())[-MAX_GITHUB_SEEN:])
    seen_failed = dict(list((cursor.get("seen_failed") or {}).items())[-MAX_GITHUB_SEEN:])
    return json.dumps(
        {
            "at": cursor.get("at"),
            "seen_ids": seen_ids,
            "seen_labels": seen_labels,
            "seen_failed": seen_failed,
        },
        separators=(",", ":"),
        sort_keys=True,
    )


def _item_labels(entry: Mapping[str, Any]) -> list[str]:
    labels: list[str] = []
    for raw in entry.get("labels") or ():
        name = raw.get("name") if isinstance(raw, Mapping) else raw
        clean = clean_host_text(_scrub_plain(str(name or "")), limit=64, single_line=True)
        if clean:
            labels.append(clean)
    return sorted(set(labels))


def _item_author(entry: Mapping[str, Any]) -> str:
    raw = entry.get("author")
    if isinstance(raw, Mapping):
        return clean_host_text(str(raw.get("login") or raw.get("name") or ""), single_line=True)
    return clean_host_text(str(raw or ""), single_line=True)


def _matches_labels(actual: Sequence[str], required: Sequence[str]) -> bool:
    if not required:
        return True
    actual_lower = {label.lower() for label in actual}
    return all(label.lower() in actual_lower for label in required)


class RulesTriggers:
    """Runs the 30 s rule trigger loop and handles local, GitHub `gh`, and relay hook events."""

    def __init__(
        self,
        store: RulesStore,
        runner: RulesRunner,
        *,
        projects: Projects | None = None,
        engine: Engine | None = None,
        pacer: Pacer | None = None,
        mac_key: str | bytes | X25519PrivateKey | None = None,
        gh_runner: GhRunner | None = None,
        gh_installed_fn: Callable[[], Awaitable[bool]] | None = None,
        repo_slug_fn: RepoSlugFn | None = None,
        tip_of_fn: TipOfFn | None = None,
        main_branch_fn: MainBranchFn | None = None,
        run_project_checks_fn: ProjectChecksFn | None = None,
        alert_fn: Callable[[RuleAlert], Awaitable[None]] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        poll_seconds: float = POLL_SECONDS,
    ) -> None:
        self.store = store
        self.runner = runner
        self._projects = projects
        self._engine = engine
        self._pacer = pacer
        self._mac_key = mac_key
        self._gh_runner: GhRunner = gh_runner or (lambda argv, folder: git_run.run(argv, folder, limit=25))
        self._gh_installed_fn = gh_installed_fn or (lambda: cli_installed("gh"))
        self._repo_slug_fn = repo_slug_fn or repo_slug
        self._tip_of_fn = tip_of_fn or tip_of
        self._main_branch_fn = main_branch_fn or _main_branch
        self._run_project_checks_fn = run_project_checks_fn
        self._alert_fn = alert_fn
        self._now_fn = now_fn or (lambda: datetime.now(UTC))
        self._has_rules = True
        self._poll_seconds = max(0.05, float(poll_seconds))

        self._task: asyncio.Task[None] | None = None
        self._tick_lock = asyncio.Lock()
        self._run_tasks: dict[str, asyncio.Task[Any]] = {}
        self._hook_tasks: set[asyncio.Task[Any]] = set()
        self._batch_defer_until: dict[str, datetime] = {}
        self._gh_last_polled: dict[str, datetime] = {}
        self._gh_collab_cache: dict[tuple[str, str], tuple[float, bool]] = {}
        self._cached_hook_ids: list[str] = []
        self._cached_paused = False
        self._relay: Relay | None = None
        self._keeper: WorkKeeper | None = None
        self._checker: WorkChecker | None = None

    def _now(self) -> datetime:
        return _as_utc(self._now_fn())

    async def _emit_alert(self, alert: RuleAlert) -> None:
        if self._alert_fn is not None:
            await self._alert_fn(alert)

    def set_mac_key(self, mac_key: str | bytes | X25519PrivateKey | None) -> None:
        self._mac_key = mac_key

    def attach(
        self,
        *,
        relay: Relay | None = None,
        keeper: WorkKeeper | None = None,
        checker: WorkChecker | None = None,
    ) -> None:
        """Connect relay hook delivery and local work callbacks to this trigger manager."""
        if relay is not None:
            self._relay = relay
            relay.on_hook = self.handle_relay_hook
            relay.hooks_provider = self.hooks_config_sync
        if keeper is not None:
            self._keeper = keeper
            keeper.on_branch_merged = self.on_branch_merged
        if checker is not None:
            self._checker = checker
            checker.on_check_failed = self.on_check_failed

    def hooks_config_sync(self) -> tuple[list[str], bool]:
        return list(self._cached_hook_ids), self._cached_paused

    async def refresh_hooks_state(self) -> tuple[list[str], bool]:
        """Refresh cached active hook IDs and global pause state, syncing the connected relay."""
        globals_row = await self.store.get_globals()
        paused = bool(globals_row["paused_all"] or globals_row["disk_paused"])
        states = await self.store.list_rule_states()
        hook_ids = [
            str(row["hook_id"])
            for row in states
            if row.get("enabled") and not row.get("paused_reason") and isinstance(row.get("hook_id"), str) and row.get("hook_id")
        ]
        self._has_rules = bool(states)
        self._cached_hook_ids = hook_ids
        self._cached_paused = paused
        if self._relay is not None and self._relay.connected:
            self._relay.send_hooks(hook_ids, paused)
        return hook_ids, paused

    def _is_rule_active(self, rule_id: str) -> bool:
        task = self._run_tasks.get(rule_id)
        return task is not None and not task.done()

    def _dispatch_rule_task(self, rule_id: str, coro: Coroutine[Any, Any, Any]) -> bool:
        if self._is_rule_active(rule_id):
            coro.close()
            return False

        async def _guarded() -> None:
            try:
                with i18n.locale("en"):
                    await coro
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Rule trigger run failed for %s: %s", rule_id, type(exc).__name__)

        task = asyncio.create_task(_guarded(), name=f"hg-rule-{rule_id}")
        self._run_tasks[rule_id] = task

        def _done(finished: asyncio.Task[Any]) -> None:
            if self._run_tasks.get(rule_id) is finished:
                self._run_tasks.pop(rule_id, None)

        task.add_done_callback(_done)
        return True

    async def wait_for_runs(self) -> None:
        """Await all in-flight rule trigger runs and relay hook tasks."""
        while True:
            pending = [t for t in (*self._run_tasks.values(), *self._hook_tasks) if not t.done()]
            if not pending:
                return
            await asyncio.gather(*pending, return_exceptions=True)

    async def start(self) -> None:
        await self.refresh_hooks_state()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._watch_the_clock(), name="hg-rules-triggers")

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        pending = [*self._run_tasks.values(), *self._hook_tasks]
        if pending:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            self._run_tasks.clear()
            self._hook_tasks.clear()
        if self._relay is not None:
            if self._relay.on_hook == self.handle_relay_hook:
                self._relay.on_hook = None
            if self._relay.hooks_provider == self.hooks_config_sync:
                self._relay.hooks_provider = None
            self._relay = None
        if self._keeper is not None:
            if self._keeper.on_branch_merged == self.on_branch_merged:
                self._keeper.on_branch_merged = None
            self._keeper = None
        if self._checker is not None:
            if self._checker.on_check_failed == self.on_check_failed:
                self._checker.on_check_failed = None
            self._checker = None

    async def _watch_the_clock(self) -> None:
        while True:
            # Clear before reading so an insert during the tick is never missed.
            self.store.rule_added.clear()
            try:
                await self.tick()
                if not self._has_rules and not self._cached_paused:
                    await self.store.rule_added.wait()
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Rule trigger tick failed: %s", type(exc).__name__)
            await asyncio.sleep(self._poll_seconds)

    # ------------------------------------------------------------------ rule loading

    async def _load_verified_spec(
        self, state: Mapping[str, Any]
    ) -> tuple[str, RuleSpec] | None:
        rule_id = str(state["id"])
        project_path = str(state["project_path"])
        try:
            spec, _, digest = await asyncio.to_thread(read_rule_toml, project_path, rule_id)
        except (Refused, RuleFileError, OSError):
            await self._pause_file_changed(rule_id)
            return None
        enabled_hash = state.get("enabled_hash")
        if enabled_hash and digest != enabled_hash:
            await self._pause_file_changed(rule_id)
            return None
        return project_path, spec

    async def _pause_file_changed(self, rule_id: str) -> None:
        await self.store.update_rule_state(rule_id, enabled=False, paused_reason="file_changed")
        await self._emit_alert(
            RuleAlert(kind="file_changed", rule_id=rule_id, message=words.RULE_FILE_CHANGED)
        )

    async def _pause_gh_error(self, rule_id: str, reason: str, message: str) -> None:
        state = await self.store.get_rule_state(rule_id)
        already_alerted = bool(state and state.get("alerted_stop"))
        await self.store.update_rule_state(
            rule_id,
            enabled=False,
            paused_reason=reason,
            alerted_stop=True,
        )
        if not already_alerted:
            await self._emit_alert(RuleAlert(kind=reason, rule_id=rule_id, message=message))

    # ------------------------------------------------------------------ main tick

    async def tick(self, *, now: datetime | None = None) -> TickReport:
        """Run one trigger pass for schedules, local tip checks, limit resets, `gh`, and batching."""
        async with self._tick_lock:
            now_utc = _as_utc(now) if now is not None else self._now()
            report = TickReport()
            globals_row = await self.store.get_globals()
            if globals_row["paused_all"]:
                report.skipped_paused = True
                await self.refresh_hooks_state()
                return report
            if globals_row["disk_paused"]:
                try:
                    await self.runner.ensure_disk_ready()
                except RuleDiskFullError:
                    report.skipped_paused = True
                    await self.refresh_hooks_state()
                    return report

            states = await self.store.list_rule_states()
            for state in states:
                if not state.get("enabled") or state.get("paused_reason"):
                    continue
                rule_id = str(state["id"])
                loaded = await self._load_verified_spec(state)
                if loaded is None:
                    report.paused_rules.append(rule_id)
                    continue
                project_path, spec = loaded
                try:
                    if spec.when.kind == "schedule":
                        await self._tick_schedule(state, project_path, spec, now_utc, report)
                    elif spec.when.kind == "local":
                        if spec.when.event == "check_failed":
                            await self._tick_check_failed_tip(state, project_path, spec, report)
                        elif spec.when.event == "limit_reset":
                            await self._tick_limit_reset(state, project_path, spec, now_utc, report)
                    elif spec.when.kind == "github":
                        count = await self._tick_github(state, project_path, spec, now_utc, report)
                        report.github_enqueued += count
                except Exception as exc:
                    logger.warning(
                        "Trigger check failed for rule %s: %s", rule_id, type(exc).__name__
                    )

            report.flushed_rules = await self.flush_due_pending(now=now_utc)
            await self.refresh_hooks_state()
            return report

    # ------------------------------------------------------------------ schedule trigger

    async def _tick_schedule(
        self,
        state: Mapping[str, Any],
        project_path: str,
        spec: RuleSpec,
        now_utc: datetime,
        report: TickReport,
    ) -> None:
        rule_id = spec.id
        due_raw = state.get("next_due_at")
        due_dt = _parse_iso_utc(str(due_raw)) if due_raw else None
        decision = evaluate_schedule(spec.when, next_due_at=due_dt, now=now_utc)
        next_iso = format_utc(decision.next_due_at.at) if decision.next_due_at is not None else None

        if decision.action == "wait":
            if next_iso is not None and next_iso != due_raw:
                await self.store.update_rule_state(rule_id, next_due_at=next_iso)
            return

        if decision.action == "skip":
            slot_stamp = format_utc(due_dt) if due_dt is not None else format_utc(now_utc)
            slot_key = f"schedule:skip:{slot_stamp}"
            now_iso = format_utc(now_utc)
            if next_iso is not None:
                await self.store.update_rule_state(rule_id, next_due_at=next_iso)
            try:
                run = await self.store.create_run(
                    owner_kind="rule",
                    owner_id=rule_id,
                    rule_id=rule_id,
                    trigger_kind="schedule",
                    slot_key=slot_key,
                    state="skipped",
                    has_result=False,
                    summary=decision.note or MISSED_SKIPPED_NOTE,
                    started_at=now_iso,
                    ended_at=now_iso,
                )
                await self.store.append_journal_event(
                    run_id=str(run["run_id"]),
                    owner_kind="rule",
                    owner_id=rule_id,
                    event_kind="schedule_skipped",
                    detail_json={
                        "missed_count": decision.missed_count,
                        "missed_truncated": decision.missed_truncated,
                        "note": decision.note or MISSED_SKIPPED_NOTE,
                    },
                    created_at=now_iso,
                )
                report.schedule_skipped.append(rule_id)
            except sqlite3.IntegrityError:
                pass
            return

        slot = decision.run_slot
        if slot is None or self._is_rule_active(rule_id):
            return
        slot_key = f"schedule:{slot.slot_key}"
        if self._dispatch_rule_task(
            rule_id,
            self._run_scheduled(
                rule_id,
                project_path,
                spec,
                slot_key,
                next_iso,
                now_utc,
                decision.note,
                decision.missed_count,
                decision.missed_truncated,
            ),
        ):
            report.schedule_triggered.append(rule_id)

    async def _run_scheduled(
        self,
        rule_id: str,
        project_path: str,
        spec: RuleSpec,
        slot_key: str,
        next_iso: str | None,
        now_utc: datetime,
        note: str | None,
        missed_count: int,
        missed_truncated: bool,
    ) -> None:
        try:
            run = await self.runner.run_rule(
                rule_id,
                project_path=project_path,
                spec=spec,
                trigger_kind="schedule",
                slot_key=slot_key,
            )
            if note in (MISSED_ONCE_NOTE, MISSED_SKIPPED_NOTE):
                await self.store.append_journal_event(
                    run_id=str(run["run_id"]),
                    owner_kind="rule",
                    owner_id=rule_id,
                    event_kind="schedule_missed",
                    detail_json={
                        "missed_count": missed_count,
                        "missed_truncated": missed_truncated,
                        "note": note,
                    },
                    created_at=format_utc(now_utc),
                )
            if next_iso is not None:
                await self.store.update_rule_state(rule_id, next_due_at=next_iso)
        except (RulePausedError, RuleDiskFullError):
            return
        except RuleRunConflictError as exc:
            if not i18n.has_key(exc.detail, "RULE_RUNNING") and next_iso is not None:
                await self.store.update_rule_state(rule_id, next_due_at=next_iso)
        except RuleBudgetError:
            if next_iso is not None:
                await self.store.update_rule_state(rule_id, next_due_at=next_iso)

    # ------------------------------------------------------------------ local triggers

    async def _default_run_project_checks(
        self, project_path: str, branch: str, tip: str
    ) -> list[dict[str, Any]]:
        if self._projects is None or self._engine is None or not self._engine.is_there:
            return []
        chosen = list(self._projects.of(project_path).checks)
        if not chosen:
            return []
        if not _is_valid_git_ref(tip):
            raise GitProblem("Invalid commit reference.")
        _ = branch
        canonical = os.path.realpath(project_path)
        copies_dir = git_work.copies_folder().resolve()
        await asyncio.to_thread(copies_dir.mkdir, mode=0o700, parents=True, exist_ok=True)
        check_temp = tempfile.TemporaryDirectory(prefix="hg-rule-check-", dir=copies_dir)
        check_path = os.path.join(check_temp.name, "tree")
        results: list[dict[str, Any]] = []
        try:
            await git_run.do(
                canonical, "worktree", "add", "--quiet", "--detach", check_path, tip, limit=300
            )
            await bring_keys(canonical, check_path)
            project_values: Any = None
            with suppress(OSError, ValueError, GitProblem):
                project_values = await load_project_values(canonical, check_path)
            for check in chosen:
                try:
                    answer = await self._engine.ask(
                        "run_check",
                        limit=PROJECT_CHECK_TIMEOUT_SECONDS,
                        path=check_path,
                        check=check.id,
                        name=check.name,
                        command=check.command,
                        folder=check.folder,
                        sandbox=command_profile("workspace"),
                    )
                    state = str(answer.get("state") or "failed")
                    results.append(
                        {
                            "check": str(answer.get("check") or check.id),
                            "name": _scrub_plain(str(answer.get("name") or check.name), project_values),
                            "state": state,
                            "failed": int(answer.get("failed") or 0),
                            "reason": answer.get("reason"),
                            "first_failure": (
                                _scrub_plain(str(answer["first_failure"]), project_values)
                                if answer.get("first_failure") is not None
                                else None
                            ),
                        }
                    )
                except (EngineProblem, WorkspaceSecurityError, TimeoutError) as exc:
                    logger.warning("Rule check watch could not start (%s)", type(exc).__name__)
                    results.append(
                        {
                            "check": check.id,
                            "name": _scrub_plain(check.name, project_values),
                            "state": "blocked",
                            "failed": 0,
                            "reason": None,
                            "first_failure": None,
                        }
                    )
        finally:
            await _cleanup_temp_worktree(canonical, check_temp)
        return results

    async def _tick_check_failed_tip(
        self,
        state: Mapping[str, Any],
        project_path: str,
        spec: RuleSpec,
        report: TickReport,
    ) -> None:
        if self._is_rule_active(spec.id):
            return
        branch = spec.when.branch or await self._main_branch_fn(project_path)
        if not branch:
            return
        tip = await self._tip_of_fn(project_path, branch)
        if not tip:
            return
        cursor_branch, cursor_tip = _parse_tip_cursor(
            str(state["last_cursor"]) if state.get("last_cursor") else None
        )
        new_cursor = f"{branch}:{tip}"
        if cursor_tip is None or (cursor_branch is not None and cursor_branch != branch):
            await self.store.update_rule_state(spec.id, last_cursor=new_cursor)
            return
        if cursor_tip == tip:
            return
        if self._run_project_checks_fn is None and (
            self._projects is None or self._engine is None or not self._engine.is_there
        ):
            return
        if self._dispatch_rule_task(
            spec.id,
            self._check_and_run_tip(project_path, spec, branch, tip, new_cursor),
        ):
            report.local_checked.append(spec.id)

    async def _check_and_run_tip(
        self,
        project_path: str,
        spec: RuleSpec,
        branch: str,
        tip: str,
        new_cursor: str,
    ) -> None:
        if self._run_project_checks_fn is not None:
            results = await self._run_project_checks_fn(project_path, branch, tip)
        else:
            if self._projects is None or self._engine is None or not self._engine.is_there:
                return
            if not self._projects.of(project_path).checks:
                await self.store.update_rule_state(spec.id, last_cursor=new_cursor)
                return
            try:
                results = await self._default_run_project_checks(project_path, branch, tip)
            except (GitProblem, OSError) as exc:
                logger.warning("Rule check watch failed for %s: %s", spec.id, type(exc).__name__)
                return

        failed = [item for item in results if item.get("state") in ("failed", "blocked")]
        if not failed:
            await self.store.update_rule_state(spec.id, last_cursor=new_cursor)
            return

        check_ids = ",".join(sorted(str(c.get("check") or c.get("name") or "") for c in failed))
        digest = hashlib.sha256(check_ids.encode("utf-8")).hexdigest()[:12]
        slot_key = f"check_failed:{branch}:{tip}:{digest}"
        try:
            await self.runner.run_rule(
                spec.id,
                project_path=project_path,
                spec=spec,
                trigger_kind="local",
                slot_key=slot_key,
            )
            await self.store.update_rule_state(spec.id, last_cursor=new_cursor)
        except (RulePausedError, RuleDiskFullError):
            return
        except RuleRunConflictError as exc:
            if not i18n.has_key(exc.detail, "RULE_RUNNING"):
                await self.store.update_rule_state(spec.id, last_cursor=new_cursor)
        except RuleBudgetError:
            await self.store.update_rule_state(spec.id, last_cursor=new_cursor)

    async def _tick_limit_reset(
        self,
        state: Mapping[str, Any],
        project_path: str,
        spec: RuleSpec,
        now_utc: datetime,
        report: TickReport,
    ) -> None:
        if self._pacer is None:
            return
        agent_id = spec.when.agent or spec.who.agent
        now_ts = now_utc.timestamp()
        try:
            outlook = self._pacer.outlook(agent_id, now_ts)
        except Exception as exc:
            logger.warning("Pacer.outlook failed for %s: %s", agent_id, type(exc).__name__)
            return
        if outlook is None:
            return

        fired_iso, waiting_iso, waiting_seen_at = _parse_limit_cursor(
            str(state["last_cursor"]) if state.get("last_cursor") else None
        )
        used_up_until = outlook.used_up_until
        if used_up_until is not None and used_up_until > now_ts:
            target_iso = format_utc(datetime.fromtimestamp(used_up_until, UTC))
            if target_iso != fired_iso:
                if target_iso != waiting_iso or outlook.seen_at != waiting_seen_at:
                    cursor_text = json.dumps(
                        {
                            "fired_reset": fired_iso,
                            "waiting_for": target_iso,
                            "seen_at": float(outlook.seen_at),
                        },
                        separators=(",", ":"),
                        sort_keys=True,
                    )
                    await self.store.update_rule_state(spec.id, last_cursor=cursor_text)
            return

        if not waiting_iso or waiting_iso == fired_iso:
            return
        waiting_dt = _parse_iso_utc(waiting_iso)
        if waiting_dt is None:
            return
        expired = now_ts >= waiting_dt.timestamp()
        cleared_early = (
            waiting_seen_at is not None
            and float(outlook.seen_at) > waiting_seen_at
            and float(outlook.left) > 0.05
        )
        if not (expired or cleared_early):
            return

        if self._is_rule_active(spec.id):
            return
        slot_key = f"limit_reset:{agent_id}:{waiting_iso}"
        if self._dispatch_rule_task(
            spec.id,
            self._run_limit_reset(spec.id, project_path, spec, slot_key, waiting_iso),
        ):
            report.local_triggered.append(spec.id)

    async def _run_limit_reset(
        self,
        rule_id: str,
        project_path: str,
        spec: RuleSpec,
        slot_key: str,
        waiting_iso: str,
    ) -> None:
        try:
            await self.runner.run_rule(
                rule_id,
                project_path=project_path,
                spec=spec,
                trigger_kind="local",
                slot_key=slot_key,
            )
            await self.store.update_rule_state(rule_id, last_cursor=waiting_iso)
        except (RulePausedError, RuleDiskFullError):
            return
        except RuleRunConflictError as exc:
            if not i18n.has_key(exc.detail, "RULE_RUNNING"):
                await self.store.update_rule_state(rule_id, last_cursor=waiting_iso)
        except RuleBudgetError:
            await self.store.update_rule_state(rule_id, last_cursor=waiting_iso)

    async def _is_rule_session(self, session_id: str | None) -> bool:
        if not session_id:
            return False
        if self._keeper is not None:
            return bool(await self._keeper.is_rule_session_async(session_id))
        async with self.store.db._connect() as conn:
            await self.store.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT 1 FROM rule_runs WHERE owner_kind = 'rule' AND session_id = ? LIMIT 1",
                (session_id,),
            ) as cur:
                return await cur.fetchone() is not None

    async def _run_local_rule(
        self,
        rule_id: str,
        project_path: str,
        spec: RuleSpec,
        slot_key: str,
        label: str,
    ) -> None:
        try:
            await self.runner.run_rule(
                rule_id,
                project_path=project_path,
                spec=spec,
                trigger_kind="local",
                slot_key=slot_key,
            )
        except RuleRunnerError as exc:
            logger.info("%s rule %s skipped: %s", label, rule_id, exc.detail)

    async def on_branch_merged(
        self,
        *,
        project: str,
        branch: str | None = None,
        target: str | None = None,
        tip: str | None = None,
        target_tip: str | None = None,
        session_id: str | None = None,
    ) -> list[str]:
        """Dispatch local `branch_merged` rules when a session flips `is_in_main` to true."""
        globals_row = await self.store.get_globals()
        if globals_row["paused_all"] or globals_row["disk_paused"]:
            return []
        canonical = os.path.realpath(project)
        dispatched: list[str] = []
        for state in await self.store.list_rule_states(project_path=canonical):
            if not state.get("enabled") or state.get("paused_reason"):
                continue
            loaded = await self._load_verified_spec(state)
            if loaded is None:
                continue
            project_path, spec = loaded
            if spec.when.kind != "local" or spec.when.event != "branch_merged":
                continue
            wanted = spec.when.branch
            if wanted is not None and wanted not in (target, branch):
                continue
            ref = tip or target_tip or uuid.uuid4().hex[:12]
            slot_key = f"branch_merged:{branch or session_id or 'any'}:{ref}"
            if self._dispatch_rule_task(
                spec.id,
                self._run_local_rule(spec.id, project_path, spec, slot_key, "branch_merged"),
            ):
                dispatched.append(spec.id)
        return dispatched

    async def on_check_failed(
        self,
        *,
        project: str,
        branch: str | None = None,
        target: str | None = None,
        session_id: str | None = None,
        is_copy: bool | None = None,
        tree: str | None = None,
        target_tip: str | None = None,
        failed_checks: Sequence[Mapping[str, Any]] = (),
    ) -> list[str]:
        """Dispatch local `check_failed` rules when non-rule session checks fail targeting `branch`."""
        if await self._is_rule_session(session_id):
            return []
        globals_row = await self.store.get_globals()
        if globals_row["paused_all"] or globals_row["disk_paused"]:
            return []
        canonical = os.path.realpath(project)
        effective_branch = (branch or target) if is_copy is False else (target or branch)
        check_ids = ",".join(
            sorted(str(item.get("check") or item.get("name") or "") for item in failed_checks)
        )
        digest = hashlib.sha256(check_ids.encode("utf-8")).hexdigest()[:12] if check_ids else "any"
        ref = tree or target_tip or uuid.uuid4().hex[:12]
        dispatched: list[str] = []
        for state in await self.store.list_rule_states(project_path=canonical):
            if not state.get("enabled") or state.get("paused_reason"):
                continue
            loaded = await self._load_verified_spec(state)
            if loaded is None:
                continue
            project_path, spec = loaded
            if spec.when.kind != "local" or spec.when.event != "check_failed":
                continue
            if spec.when.branch is not None and spec.when.branch != effective_branch:
                continue
            slot_key = f"check_failed:{effective_branch or 'any'}:{ref}:{digest}"
            if self._dispatch_rule_task(
                spec.id,
                self._run_local_rule(spec.id, project_path, spec, slot_key, "check_failed"),
            ):
                dispatched.append(spec.id)
        return dispatched

    # ------------------------------------------------------------------ GitHub gh polling

    async def _gh_auth_status(self, folder: str) -> HostStatus:
        if not await self._gh_installed_fn():
            return HostStatus(kind="github", cli="gh", installed=False, signed_in=False)
        try:
            code, out, err = await self._gh_runner(["gh", "auth", "status"], folder)
        except FileNotFoundError:
            return HostStatus(kind="github", cli="gh", installed=False, signed_in=False)
        except (GitProblem, OSError):
            return HostStatus(kind="github", cli="gh", installed=True, signed_in=False)
        if code != 0:
            return HostStatus(kind="github", cli="gh", installed=True, signed_in=False)
        _, active, accounts = parse_auth_accounts(f"{out}\n{err}")
        return HostStatus(
            kind="github",
            cli="gh",
            installed=True,
            signed_in=True,
            account=active,
            username=active,
            accounts=accounts,
        )

    async def _gh_json_list(self, argv: list[str], folder: str) -> list[dict[str, Any]] | None:
        try:
            code, out, err = await self._gh_runner(argv, folder)
        except FileNotFoundError as exc:
            raise HostProblem(words.host_not_installed("GitHub", "gh")) from exc
        except (GitProblem, OSError) as exc:
            logger.warning("GitHub poll command failed (%s)", type(exc).__name__)
            return None
        if code != 0:
            combined = f"{err}\n{out}"
            if is_auth_error(combined):
                raise HostAuthError(words.host_not_signed_in("GitHub", "gh auth login"))
            logger.warning("GitHub poll exited %s", code)
            return None
        try:
            parsed = parse_json(out, "gh")
        except HostProblem:
            logger.warning("GitHub poll returned invalid JSON")
            return None
        if not isinstance(parsed, list):
            return None
        return [item for item in parsed if isinstance(item, dict)]

    async def _author_allowed(
        self,
        entry: Mapping[str, Any],
        *,
        author_filter: str,
        folder: str,
        active_account: str | None,
        now_ts: float,
    ) -> bool:
        if author_filter == "any":
            return True
        author = _item_author(entry)
        if not author:
            return False
        if author_filter == "self":
            return bool(active_account) and author.lower() == active_account.lower()
        # author_filter == "collaborator": fail closed if permission cannot be verified.
        assoc = str(entry.get("authorAssociation") or "").upper()
        if assoc in _COLLABORATOR_ASSOCS:
            return True
        if assoc in _NON_COLLABORATOR_ASSOCS:
            return False
        if _HANDLE_RE.fullmatch(author) is None:
            return False
        slug = await self._repo_slug_fn(folder)
        if not slug:
            return False
        cache_key = (slug, author.lower())
        cached = self._gh_collab_cache.get(cache_key)
        if cached is not None and now_ts - cached[0] < 300.0:
            return cached[1]
        try:
            code, out, err = await self._gh_runner(
                ["gh", "api", f"repos/{slug}/collaborators/{author}"], folder
            )
        except (GitProblem, OSError):
            return False
        if code != 0 and is_auth_error(f"{err}\n{out}"):
            raise HostAuthError(words.host_not_signed_in("GitHub", "gh auth login"))
        allowed = code == 0
        self._gh_collab_cache[cache_key] = (now_ts, allowed)
        return allowed

    async def _tick_github(
        self,
        state: Mapping[str, Any],
        project_path: str,
        spec: RuleSpec,
        now_utc: datetime,
        report: TickReport,
    ) -> int:
        rule_id = spec.id
        interval = max(
            MIN_GITHUB_INTERVAL_SECONDS,
            min(MAX_GITHUB_INTERVAL_SECONDS, int(spec.when.interval_seconds)),
        )
        last_polled = self._gh_last_polled.get(rule_id)
        if last_polled is not None and (now_utc - last_polled).total_seconds() < interval:
            return 0
        self._gh_last_polled[rule_id] = now_utc

        status = await self._gh_auth_status(project_path)
        if not status.installed:
            await self._pause_gh_error(
                rule_id, "gh_missing", words.host_not_installed("GitHub", "gh")
            )
            report.paused_rules.append(rule_id)
            return 0
        if not status.signed_in:
            await self._pause_gh_error(
                rule_id, "gh_signed_out", words.host_not_signed_in("GitHub", "gh auth login")
            )
            report.paused_rules.append(rule_id)
            return 0

        event = spec.when.event or ""
        is_issue = event.startswith("issue_")
        if is_issue:
            argv = [
                "gh",
                "issue",
                "list",
                "--state=all",
                "--search=sort:updated-desc",
                "--limit=100",
                "--json",
                _GH_ISSUE_FIELDS,
            ]
        elif event == "pr_check_failed":
            # Only open PRs can fail checks; sort by updatedAt so active PRs stay inside the 100-item page.
            argv = [
                "gh",
                "pr",
                "list",
                "--state=open",
                "--search=sort:updated-desc",
                "--limit=100",
                "--json",
                _GH_PR_FIELDS,
            ]
        else:
            argv = [
                "gh",
                "pr",
                "list",
                "--state=all",
                "--search=sort:updated-desc",
                "--limit=100",
                "--json",
                _GH_PR_FIELDS,
            ]
        try:
            items = await self._gh_json_list(argv, project_path)
        except HostAuthError as exc:
            await self._pause_gh_error(rule_id, "gh_signed_out", str(exc))
            report.paused_rules.append(rule_id)
            return 0
        except HostProblem as exc:
            await self._pause_gh_error(rule_id, "gh_missing", str(exc))
            report.paused_rules.append(rule_id)
            return 0
        if items is None:
            return 0

        raw_cursor = state.get("last_cursor")
        now_iso = format_utc(now_utc)
        if not raw_cursor:
            seed_ids: list[str] = []
            seed_labels: dict[str, list[str]] = {}
            seed_failed: dict[str, str] = {}
            for entry in items:
                number = entry.get("number")
                if not isinstance(number, int) or isinstance(number, bool):
                    continue
                if event in ("issue_opened", "pr_opened"):
                    item_stamp = str(entry.get("createdAt") or entry.get("updatedAt") or "")
                else:
                    item_stamp = str(entry.get("updatedAt") or entry.get("createdAt") or "")
                if item_stamp:
                    seed_ids.append(f"{event}:{number}:{item_stamp}")
                if event == "issue_labeled":
                    seed_labels[str(number)] = _item_labels(entry)
                elif event == "pr_check_failed":
                    checks, _, _ = _checks_from_rollup(entry.get("statusCheckRollup"))
                    failed_names = sorted(c.name for c in checks if c.state == "failed")
                    if failed_names:
                        head_sha = str(entry.get("headRefOid") or "")
                        seed_failed[str(number)] = f"{head_sha}:{','.join(failed_names)}"
            cursor = {
                "at": now_iso,
                "seen_ids": seed_ids[-MAX_GITHUB_SEEN:],
                "seen_labels": seed_labels,
                "seen_failed": seed_failed,
            }
            await self.store.update_rule_state(rule_id, last_cursor=_dump_gh_cursor(cursor))
            return 0

        cursor = _parse_gh_cursor(str(raw_cursor))
        cursor_dt = _parse_iso_utc(cursor["at"]) or datetime.fromtimestamp(0, UTC)
        seen_ids: list[str] = list(cursor["seen_ids"])
        seen_id_set = set(seen_ids)
        seen_labels: dict[str, list[str]] = dict(cursor["seen_labels"])
        seen_failed: dict[str, str] = dict(cursor["seen_failed"])
        max_dt = cursor_dt
        enqueued = 0

        for entry in items:
            number = entry.get("number")
            if not isinstance(number, int) or isinstance(number, bool):
                continue
            labels = _item_labels(entry)
            base_branch = str(entry.get("baseRefName") or "")
            head_branch = str(entry.get("headRefName") or "")
            if event in ("issue_opened", "pr_opened"):
                item_stamp = str(entry.get("createdAt") or entry.get("updatedAt") or "")
            else:
                item_stamp = str(entry.get("updatedAt") or entry.get("createdAt") or "")
            item_dt = _parse_iso_utc(item_stamp)
            if event != "pr_check_failed" and item_dt is None:
                continue

            event_key = f"{event}:{number}:{item_stamp}"
            if event == "issue_labeled":
                assert item_dt is not None
                prev_labels = seen_labels.get(str(number))
                seen_labels.pop(str(number), None)
                seen_labels[str(number)] = labels
                if prev_labels == labels:
                    continue
                if prev_labels is None:
                    created_dt = _parse_iso_utc(str(entry.get("createdAt") or ""))
                    # Evicted or unseeded older issues lack a label baseline, so skip instead of guessing.
                    if created_dt is None or created_dt < cursor_dt:
                        continue
                else:
                    added_lower = {lbl.lower() for lbl in labels} - {lbl.lower() for lbl in prev_labels}
                    if not added_lower:
                        continue
                    if spec.when.labels and not any(lbl.lower() in added_lower for lbl in spec.when.labels):
                        continue
                if item_dt < cursor_dt or event_key in seen_id_set:
                    continue
                if item_dt > max_dt:
                    max_dt = item_dt
            elif event == "pr_check_failed":
                checks, _, _ = _checks_from_rollup(entry.get("statusCheckRollup"))
                failed_names = sorted(c.name for c in checks if c.state == "failed")
                head_sha = str(entry.get("headRefOid") or "")
                sig = f"{head_sha}:{','.join(failed_names)}" if failed_names else ""
                prev_sig = seen_failed.get(str(number), "")
                if not sig:
                    seen_failed.pop(str(number), None)
                    continue
                # Transition against seen_failed because check failures do not bump PR updatedAt on GitHub.
                seen_failed.pop(str(number), None)
                seen_failed[str(number)] = sig
                if sig == prev_sig:
                    continue
                if item_dt is not None and item_dt > max_dt:
                    max_dt = item_dt
                latest_check_at = max((c.at for c in checks if c.state == "failed" and c.at), default="")
                if latest_check_at:
                    item_stamp = latest_check_at
            else:
                assert item_dt is not None
                if item_dt < cursor_dt or event_key in seen_id_set:
                    continue
                if item_dt > max_dt:
                    max_dt = item_dt

            if not _matches_labels(labels, spec.when.labels):
                continue
            if spec.when.branch:
                if event in ("pr_opened", "pr_updated"):
                    if base_branch != spec.when.branch:
                        continue
                elif event == "pr_check_failed":
                    if spec.when.branch not in (base_branch, head_branch):
                        continue

            try:
                allowed = await self._author_allowed(
                    entry,
                    author_filter=spec.when.author_filter,
                    folder=project_path,
                    active_account=status.username or status.account,
                    now_ts=now_utc.timestamp(),
                )
            except HostAuthError as exc:
                await self._pause_gh_error(rule_id, "gh_signed_out", str(exc))
                report.paused_rules.append(rule_id)
                return enqueued
            if not allowed:
                continue

            summary: dict[str, Any] = {
                "event": event,
                "number": number,
                "title": clean_host_text(
                    _scrub_plain(str(entry.get("title") or "")), limit=160, single_line=True
                ),
                "url": clean_url(entry.get("url")),
                "author": _item_author(entry),
                "labels": labels,
                "body_excerpt": clean_host_text(
                    _scrub_plain(str(entry.get("body") or "")), limit=BODY_EXCERPT_CHARS
                ),
                "updated_at": item_stamp,
            }
            if not is_issue:
                summary["base"] = base_branch
                summary["head"] = head_branch
                if entry.get("headRefOid"):
                    summary["head_sha"] = str(entry["headRefOid"])
            if event == "pr_check_failed":
                checks, _, _ = _checks_from_rollup(entry.get("statusCheckRollup"))
                summary["failed_checks"] = [
                    c.name for c in checks if c.state == "failed"
                ][:20]

            await self.store.enqueue_pending_event(
                rule_id=rule_id,
                source="github",
                summary_json=summary,
                received_at=now_iso,
                flush_window_seconds=DEFAULT_FLUSH_WINDOW_SECONDS,
            )
            seen_ids.append(event_key)
            seen_id_set.add(event_key)
            enqueued += 1

        cursor["at"] = format_utc(max_dt)
        cursor["seen_ids"] = seen_ids[-MAX_GITHUB_SEEN:]
        cursor["seen_labels"] = seen_labels
        cursor["seen_failed"] = seen_failed
        await self.store.update_rule_state(rule_id, last_cursor=_dump_gh_cursor(cursor))
        return enqueued

    # ------------------------------------------------------------------ relay web messages

    def handle_relay_hook(self, delivery_id: str, box: str) -> None:
        """Non-blocking callback wired to `Relay.on_hook`."""
        if len(self._hook_tasks) >= MAX_CONCURRENT_HOOK_TASKS:
            logger.warning("Dropping wormhole_hook while task limit is reached")
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._handle_hook_safely(delivery_id, box))
        self._hook_tasks.add(task)
        task.add_done_callback(self._hook_tasks.discard)

    async def _handle_hook_safely(self, delivery_id: str, box: str) -> None:
        try:
            await self.handle_hook_frame(delivery_id, box)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Failed to process wormhole_hook: %s", type(exc).__name__)

    async def handle_hook_frame(
        self,
        delivery_id: str,
        box: str,
        *,
        now: datetime | None = None,
    ) -> HookOutcome:
        """Decrypt, verify, deduplicate, filter, and batch a single relay `wormhole_hook` frame."""
        now_utc = _as_utc(now) if now is not None else self._now()
        globals_row = await self.store.get_globals()
        if globals_row["paused_all"]:
            return HookOutcome(False, "rules_paused")
        if globals_row["disk_paused"]:
            return HookOutcome(False, "disk_paused")
        if self._mac_key is None:
            return HookOutcome(False, "missing_host_key")
        if _DELIVERY_ID_RE.fullmatch(delivery_id) is None:
            return HookOutcome(False, "invalid_delivery_id")

        try:
            envelope = open_hook_box(
                box,
                mac_key=self._mac_key,
                outer_delivery_id=delivery_id,
            )
        except NoiseError:
            return HookOutcome(False, "decrypt_failed")

        state = await self.store.get_rule_state_by_hook(envelope.hook_id)
        if state is None:
            return HookOutcome(False, "hook_not_found")
        rule_id = str(state["id"])
        if not state.get("enabled") or state.get("paused_reason"):
            return HookOutcome(False, "rule_disabled", rule_id=rule_id)

        loaded = await self._load_verified_spec(state)
        if loaded is None:
            return HookOutcome(False, "file_changed", rule_id=rule_id)
        _, spec = loaded
        if spec.when.kind != "webhook":
            return HookOutcome(False, "not_webhook_rule", rule_id=rule_id)

        secret = await asyncio.to_thread(self.store.secrets.get_secret, envelope.hook_id)
        if not secret:
            return HookOutcome(False, "missing_secret", rule_id=rule_id)

        ok, status, payload = verify_webhook_envelope(
            envelope,
            scheme=spec.when.scheme,
            secret=secret,
            accept_queued=spec.when.accept_queued,
            now=now_utc,
        )
        if not ok:
            return HookOutcome(False, status, rule_id=rule_id)

        now_iso = format_utc(now_utc)
        recorded = await self.store.record_delivery(
            envelope.hook_id, envelope.delivery_id, received_at=now_iso
        )
        if not recorded:
            return HookOutcome(False, "duplicate", rule_id=rule_id)

        if not match_webhook_filters(payload, spec.when.filters):
            return HookOutcome(False, "filtered", rule_id=rule_id)

        summary = _bounded_webhook_summary(envelope, spec.when.scheme, payload)
        event = await self.store.enqueue_pending_event(
            rule_id=rule_id,
            source="webhook",
            summary_json=summary,
            received_at=now_iso,
            flush_window_seconds=DEFAULT_FLUSH_WINDOW_SECONDS,
        )
        return HookOutcome(True, "queued", rule_id=rule_id, event_id=str(event["id"]))

    # ------------------------------------------------------------------ 60 s coalescing flush

    async def _peek_batch(
        self, rule_id: str, cutoff_iso: str, *, max_batch: int = DEFAULT_BATCH_LIMIT
    ) -> tuple[list[dict[str, Any]], list[str], int]:
        limit = max(1, int(max_batch))
        async with self.store.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.store.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                """
                SELECT * FROM rule_pending_events
                WHERE rule_id = ? AND flush_at <= ?
                ORDER BY received_at ASC, rowid ASC
                """,
                (rule_id, cutoff_iso),
            ) as cur:
                all_rows = [dict(row) for row in await cur.fetchall()]
        if not all_rows:
            return [], [], 0
        all_ids = [str(row["id"]) for row in all_rows]
        real_rows: list[dict[str, Any]] = []
        extra_real = 0
        marker_overflow = 0
        for row in all_rows:
            marker_count = _parse_overflow_marker(str(row["summary_json"]))
            if marker_count is not None:
                marker_overflow += marker_count
            elif len(real_rows) < limit:
                real_rows.append(row)
            else:
                extra_real += 1
        return real_rows, all_ids, extra_real + marker_overflow

    async def _delete_pending_ids(self, row_ids: Sequence[str]) -> None:
        if not row_ids:
            return
        ids = list(row_ids)

        async def _op() -> None:
            async with self.store.db._connect(isolation_level=None) as conn:
                await self.store.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    for offset in range(0, len(ids), _DELETE_CHUNK_SIZE):
                        chunk = ids[offset : offset + _DELETE_CHUNK_SIZE]
                        marks = ", ".join("?" for _ in chunk)
                        await conn.execute(
                            f"DELETE FROM rule_pending_events WHERE id IN ({marks})",
                            chunk,
                        )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        await self.store.db._run_write(_op)

    async def _has_run_slot(self, rule_id: str, slot_key: str) -> bool:
        async with self.store.db._connect() as conn:
            await self.store.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT 1 FROM rule_runs WHERE owner_kind = 'rule' AND owner_id = ? AND slot_key = ? LIMIT 1",
                (rule_id, slot_key),
            ) as cur:
                return await cur.fetchone() is not None

    async def _drain_batch(
        self, rule_id: str, cutoff_iso: str, *, max_batch: int = DEFAULT_BATCH_LIMIT
    ) -> tuple[list[dict[str, Any]], int]:
        limit = max(1, int(max_batch))

        async def _op() -> tuple[list[dict[str, Any]], int]:
            async with self.store.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.store.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        """
                        SELECT * FROM rule_pending_events
                        WHERE rule_id = ? AND flush_at <= ?
                        ORDER BY received_at ASC, rowid ASC
                        """,
                        (rule_id, cutoff_iso),
                    ) as cur:
                        all_rows = [dict(row) for row in await cur.fetchall()]
                    if not all_rows:
                        await conn.execute("COMMIT")
                        return [], 0
                    real_rows: list[dict[str, Any]] = []
                    extra_real = 0
                    marker_overflow = 0
                    for row in all_rows:
                        marker_count = _parse_overflow_marker(str(row["summary_json"]))
                        if marker_count is not None:
                            marker_overflow += marker_count
                        elif len(real_rows) < limit:
                            real_rows.append(row)
                        else:
                            extra_real += 1
                    await conn.execute(
                        "DELETE FROM rule_pending_events WHERE rule_id = ? AND flush_at <= ?",
                        (rule_id, cutoff_iso),
                    )
                    await conn.execute("COMMIT")
                    return real_rows, extra_real + marker_overflow
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self.store.db._run_write(_op)

    async def _restore_batch(
        self, rule_id: str, rows: Sequence[Mapping[str, Any]], overflow_count: int
    ) -> None:
        for row in rows:
            await self.store.enqueue_pending_event(
                rule_id=rule_id,
                source=str(row["source"]),
                summary_json=str(row["summary_json"]),
                event_id=str(row["id"]),
                received_at=str(row["received_at"]),
                flush_window_seconds=0,
            )
        if overflow_count > 0:
            source = str(rows[0]["source"]) if rows else "webhook"
            await self.store.enqueue_pending_event(
                rule_id=rule_id,
                source=source,
                summary_json={"overflow_count": overflow_count},
                received_at=str(rows[-1]["received_at"]) if rows else format_utc(self._now()),
                flush_window_seconds=0,
            )

    def _build_batch_events(
        self, rows: Sequence[Mapping[str, Any]], overflow_count: int
    ) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for row in rows:
            try:
                loaded_item = json.loads(str(row["summary_json"]))
                events.append(loaded_item if isinstance(loaded_item, dict) else {"value": loaded_item})
            except ValueError:
                events.append({"summary": str(row["summary_json"])})
        if overflow_count > 0:
            if len(events) >= DEFAULT_BATCH_LIMIT:
                # format_external_events shows only the first 50 items and counts extras as "and N more events".
                extra_markers = min(overflow_count, MAX_OVERFLOW_MARKERS)
                events.extend({"overflow": True} for _ in range(extra_markers))
            else:
                label = "event" if overflow_count == 1 else "events"
                events.append({"overflow_summary": f"and {overflow_count} more {label}"})
        return events

    async def _run_batched_events(
        self,
        rule_id: str,
        project_path: str,
        spec: RuleSpec,
        source: str,
        slot_key: str,
        all_ids: Sequence[str],
        events: Sequence[Mapping[str, Any]],
    ) -> None:
        try:
            await self.runner.run_rule(
                rule_id,
                project_path=project_path,
                spec=spec,
                trigger_kind=source,
                slot_key=slot_key,
                external_events=events,
                external_source=source,
            )
            self._batch_defer_until.pop(rule_id, None)
            await self._delete_pending_ids(all_ids)
        except (RulePausedError, RuleDiskFullError):
            return
        except RuleRunConflictError as exc:
            if not i18n.has_key(exc.detail, "RULE_RUNNING") and await self._has_run_slot(rule_id, slot_key):
                await self._delete_pending_ids(all_ids)
        except RuleBudgetError as exc:
            self._batch_defer_until[rule_id] = self._now() + timedelta(seconds=BATCH_DEFER_SECONDS)
            logger.info("Batched run for rule %s deferred: %s", rule_id, exc.detail)
        except RuleRunnerError as exc:
            self._batch_defer_until[rule_id] = self._now() + timedelta(seconds=BATCH_DEFER_SECONDS)
            logger.warning("Batched run for rule %s deferred: %s", rule_id, exc.detail)
        except Exception as exc:
            if await self._has_run_slot(rule_id, slot_key):
                await self._delete_pending_ids(all_ids)
            else:
                self._batch_defer_until[rule_id] = self._now() + timedelta(seconds=BATCH_DEFER_SECONDS)
                logger.warning("Batched run for rule %s failed: %s", rule_id, type(exc).__name__)

    async def flush_due_pending(self, *, now: datetime | None = None) -> list[str]:
        """Dispatch one batched run per rule with due pending events (max 50 summaries + overflow)."""
        now_utc = _as_utc(now) if now is not None else self._now()
        now_iso = format_utc(now_utc)
        globals_row = await self.store.get_globals()
        if globals_row["paused_all"] or globals_row["disk_paused"]:
            return []

        flushed: list[str] = []
        for rule_id in await self.store.due_pending_rule_ids(now=now_iso):
            if self._is_rule_active(rule_id):
                continue
            deferred_until = self._batch_defer_until.get(rule_id)
            if deferred_until is not None and now_utc < deferred_until:
                continue
            state = await self.store.get_rule_state(rule_id)
            if state is None or not state.get("enabled") or state.get("paused_reason"):
                continue
            loaded = await self._load_verified_spec(state)
            if loaded is None:
                continue
            project_path, spec = loaded
            try:
                await self.runner.ensure_disk_ready([project_path], rule_id=rule_id)
            except RuleDiskFullError:
                break
            rows, all_ids, overflow_count = await self._peek_batch(
                rule_id, now_iso, max_batch=DEFAULT_BATCH_LIMIT
            )
            if not all_ids:
                continue

            source = str(rows[0]["source"]) if rows else (
                spec.when.kind if spec.when.kind in ("github", "webhook") else "webhook"
            )
            if source not in ("github", "webhook"):
                source = spec.when.kind if spec.when.kind in ("github", "webhook") else "webhook"
            batch_ids = ",".join(sorted(all_ids))
            batch_digest = hashlib.sha256(batch_ids.encode("utf-8")).hexdigest()[:16]
            slot_key = f"{source}:{batch_digest}"
            if await self._has_run_slot(rule_id, slot_key):
                await self._delete_pending_ids(all_ids)
                continue
            events = self._build_batch_events(rows, overflow_count)
            if self._dispatch_rule_task(
                rule_id,
                self._run_batched_events(
                    rule_id,
                    project_path,
                    spec,
                    source,
                    slot_key,
                    all_ids,
                    events,
                ),
            ):
                flushed.append(rule_id)
        return flushed
