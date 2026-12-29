"""Durable store, write-ahead journal, webhook secret store, and atomic file writes for rules.

The journal tables (`rule_runs`, `rule_step_runs`, `rule_journal_events`) and suggestion tables
(`rule_suggestions`, `rule_dismissals`) are shared with night shift (`owner_kind = "night"`).
Every journal connection enforces `PRAGMA synchronous = FULL`.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import threading
import uuid
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from . import i18n, words
from .db import Database, utc_now
from .files import disk, keeping, spots
from .files import text as texts
from .files.hiding import Values, has_secret, without_secrets
from .files.net import combine_values, get_global_values, set_global_source
from .files.spots import Refused, Spot
from .rules_file import (
    MAX_FILE_BYTES,
    STEP_EFFECTS,
    RuleFileError,
    RuleSecretError,
    RuleSpec,
    format_rule_toml,
    parse_rule_toml,
    rule_hash,
    rule_rel_path,
)

OWNER_KINDS: tuple[str, ...] = ("rule", "night")
WEBHOOK_GLOBAL_SOURCE = "rules_webhooks"
MAX_RESULT_JSON_BYTES = 64 * 1024
MAX_INSTRUCTION_BYTES = 2 * 1024 * 1024
DEFAULT_FLUSH_WINDOW_SECONDS = 60
DEFAULT_BATCH_LIMIT = 50
SUGGESTION_STATUSES: frozenset[str] = frozenset({"pending", "accepted", "snoozed", "dismissed"})
TERMINAL_RUN_STATES: frozenset[str] = frozenset(
    {
        "succeeded",
        "failed",
        "cancelled",
        "skipped",
        "denied",
        "ready",
        "needs_you",
        "not_done",
        "completed",
    }
)
INSTRUCTION_NAMES: tuple[str, ...] = ("AGENTS.md", "CLAUDE.md")

_INDEX_FILE = "index.json"
_KEPT_ID_RE = re.compile(r"[0-9a-f]{32}", re.ASCII)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SKIP_SCRUB_KEYS: frozenset[str] = frozenset(
    {
        "type",
        "sha256",
        "payload_sha256",
        "idempotency_key",
        "event_kind",
        "owner_kind",
        "state",
        "effect",
        "source",
    }
)
_UNSET: Any = object()
_USE_DIR_FD = os.name != "nt" and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
_O_BINARY = getattr(os, "O_BINARY", 0)


class RuleStoreError(RuntimeError):
    """Base error raised by rule persistence helpers."""


class RuleKeyUnavailableError(RuleStoreError):
    """Raised when the Mac Keychain key cannot be obtained to encrypt a webhook secret."""

    status_code = 503

    def __init__(self, detail: str = words.RULE_KEY_UNAVAILABLE) -> None:
        super().__init__(detail)
        self.detail = detail


class RuleFileConflictError(RuleStoreError):
    """Raised when an expected file hash does not match what is on disk."""

    status_code = 409

    def __init__(self, detail: str = words.RULE_TARGET_CHANGED) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class WrittenFile:
    path: str
    rel_path: str
    sha256: str
    backup_path: str | None = None


def step_idempotency_key(run_id: str, step_id: str, attempt: int) -> str:
    """Return the per-attempt idempotency key so retries preserve separate step rows."""
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
        raise ValueError("Step attempt must be a positive integer.")
    return hashlib.sha256(f"{run_id}:{step_id}:{attempt}".encode("utf-8")).hexdigest()


def generate_webhook_secret() -> str:
    return secrets.token_urlsafe(32)


def generate_hook_id() -> str:
    return secrets.token_urlsafe(18)


def _check_owner_kind(owner_kind: str) -> str:
    if owner_kind not in OWNER_KINDS:
        raise ValueError(f"Unsupported owner_kind: {owner_kind!r}")
    return owner_kind


def _parse_utc(timestamp: str) -> datetime:
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _combined_values(extra_values: Values | None = None) -> Values | None:
    return combine_values(extra_values, get_global_values())


def _scrub_text(text: str | None, extra_values: Values | None = None) -> str | None:
    if text is None:
        return None
    return _scrub_text_with(text, _combined_values(extra_values))


def _scrub_text_with(text: str, values: Values | None) -> str:
    cleaned = values.out_of(text) if values is not None else text
    return without_secrets(cleaned)


def _should_skip_scrub(key: str) -> bool:
    return key in _SKIP_SCRUB_KEYS or key == "id" or key.endswith("_id")


def _scrub_value(value: Any, values: Values | None = None, key: str = "") -> Any:
    if isinstance(value, str):
        if _should_skip_scrub(key):
            return value
        return _scrub_text_with(value, values)
    if isinstance(value, Mapping):
        return {str(k): _scrub_value(v, values, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_value(item, values, key) for item in value]
    if isinstance(value, tuple):
        return [_scrub_value(item, values, key) for item in value]
    return value


def _serialize_scrubbed_json(
    value: Mapping[str, Any] | list[Any] | str | None,
    *,
    extra_values: Values | None = None,
) -> str | None:
    if value is None:
        return None
    values = _combined_values(extra_values)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return json.dumps(_scrub_text_with(value, values), ensure_ascii=False)
        return json.dumps(_scrub_value(parsed, values), ensure_ascii=False)
    return json.dumps(_scrub_value(value, values), ensure_ascii=False)


def _cap_result_json(raw: str | None, limit: int = MAX_RESULT_JSON_BYTES) -> str | None:
    if raw is None:
        return None
    encoded = raw.encode("utf-8")
    if len(encoded) <= limit:
        return raw
    size = len(encoded)
    low, high = 0, min(len(raw), limit)
    best = json.dumps({"truncated": True, "size_bytes": size, "preview": ""}, ensure_ascii=False)
    while low <= high:
        mid = (low + high) // 2
        candidate = json.dumps(
            {"truncated": True, "size_bytes": size, "preview": raw[:mid]},
            ensure_ascii=False,
        )
        if len(candidate.encode("utf-8")) <= limit:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def _read_all_fd(fd: int, max_bytes: int | None = None) -> bytes:
    chunks: list[bytes] = []
    remaining = None if max_bytes is None else max_bytes + 1
    while remaining is None or remaining > 0:
        size = 1 << 20 if remaining is None else min(remaining, 1 << 20)
        chunk = os.read(fd, size)
        if not chunk:
            break
        chunks.append(chunk)
        if remaining is not None:
            remaining -= len(chunk)
    return b"".join(chunks)


def _fsync_dir(dir_fd: int) -> None:
    if dir_fd < 0:
        return
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
            raise


def _atomic_write_in_dir(dir_fd: int, target_name: str, data: bytes, *, mode: int = 0o644) -> None:
    tmp_name = f".{target_name}.{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=dir_fd)
    try:
        try:
            os.fchmod(fd, mode)
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_name, target_name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        _fsync_dir(dir_fd)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_name, dir_fd=dir_fd)
        raise


def _atomic_write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _USE_DIR_FD:
        if path.parent.is_symlink() or not path.parent.is_dir():
            raise OSError(errno.ENOTDIR, "Not a directory")
        tmp_path = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
        try:
            try:
                _write_all(fd, data)
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp_path, path)
        except BaseException:
            with suppress(OSError):
                os.unlink(tmp_path)
            raise
        return
    dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(dir_fd, 0o700)
        _atomic_write_in_dir(dir_fd, path.name, data, mode=0o600)
    finally:
        os.close(dir_fd)


def _learn_secret(values: Values, secret: str) -> None:
    values.learn(WEBHOOK_GLOBAL_SOURCE, f'{{"WEBHOOK_SECRET": {json.dumps(secret)}}}')


# ------------------------------------------------------------------ atomic file helpers


def _read_regular_no_symlink(
    dir_fd: int, name: str, *, max_bytes: int | None = None, full_path: str | Path | None = None
) -> tuple[bytes, int]:
    if dir_fd < 0:
        if full_path is None:
            raise OSError(errno.EBADF, "Missing path for non-fd read")
        info = os.stat(full_path, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            raise Refused(403, words.FILE_LEADS_OUT)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(404, words.NOT_A_FILE)
        fd = os.open(full_path, os.O_RDONLY | _O_BINARY)
        try:
            return _read_all_fd(fd, max_bytes), stat.S_IMODE(info.st_mode)
        finally:
            os.close(fd)
    info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    if stat.S_ISLNK(info.st_mode):
        raise Refused(403, words.FILE_LEADS_OUT)
    if not stat.S_ISREG(info.st_mode):
        raise Refused(404, words.NOT_A_FILE)
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        return _read_all_fd(fd, max_bytes), stat.S_IMODE(info.st_mode)
    finally:
        os.close(fd)


def file_sha256(project_path: str | Path, rel_path: str) -> str | None:
    """Return the SHA-256 hex digest of a regular project file, or None if absent."""
    spot = spots.find(str(project_path), rel_path, follows=False)
    if not spot.path:
        return None
    with spots.held(spot) as folder:
        try:
            data, _ = _read_regular_no_symlink(
                folder, spot.name, max_bytes=MAX_INSTRUCTION_BYTES, full_path=spot.full
            )
        except FileNotFoundError:
            return None
    if len(data) > MAX_INSTRUCTION_BYTES:
        raise Refused(413, words.FILE_TOO_LARGE)
    return rule_hash(data)


def write_rule_toml(
    project_path: str | Path,
    spec: RuleSpec,
    *,
    expected_hash: Any = _UNSET,
) -> WrittenFile:
    """Validate and atomically write `.hypergravity/rules/<slug>.toml` using `disk` helpers."""
    data = format_rule_toml(spec).encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise RuleFileError("Rule file is too large.")
    rel = rule_rel_path(spec.id)
    root = str(project_path)
    exists = False
    spot: Spot | None = None
    try:
        spot = spots.find(root, rel, follows=False)
    except Refused as exc:
        if not (exc.status == 404 and i18n.has_key(exc.detail, "NO_SUCH_FILE")):
            raise
    else:
        exists = _check_not_symlink(spot)

    if exists:
        assert spot is not None
        found = disk.read(spot, MAX_FILE_BYTES)
        if found.data is None:
            raise RuleFileError("Rule file is too large.")
        if not found.can_write:
            raise Refused(403, words.FILE_NOT_ALLOWED)
        if expected_hash is not _UNSET and (expected_hash is None or rule_hash(found.data) != expected_hash):
            raise RuleFileConflictError
        try:
            disk.replace(spot, data, found)
        except disk.Changed as exc:
            raise RuleFileConflictError from exc
        return WrittenFile(path=spot.full, rel_path=spot.path, sha256=rule_hash(data))

    if expected_hash is not _UNSET and expected_hash is not None:
        raise RuleFileConflictError
    if spot is None:
        spot = disk.room_for(root, rel)
    try:
        disk.make(spot, data)
    except Refused as exc:
        if exc.status == 400 and i18n.has_key(exc.detail, "NAME_IS_TAKEN"):
            raise RuleFileConflictError from exc
        raise
    return WrittenFile(path=spot.full, rel_path=spot.path, sha256=rule_hash(data))


def read_rule_toml(project_path: str | Path, slug: str) -> tuple[RuleSpec, str, str]:
    """Read, validate, and hash an existing `.hypergravity/rules/<slug>.toml` file."""
    rel = rule_rel_path(slug)
    spot = spots.find(str(project_path), rel, follows=False)
    with spots.held(spot) as folder:
        data, _ = _read_regular_no_symlink(folder, spot.name, max_bytes=MAX_FILE_BYTES, full_path=spot.full)
    if len(data) > MAX_FILE_BYTES:
        raise RuleFileError("Rule file is too large.")
    text = data.decode("utf-8")
    spec = parse_rule_toml(text, expected_slug=slug)
    return spec, text, rule_hash(data)


def delete_rule_toml(project_path: str | Path, slug: str) -> bool:
    """Remove `.hypergravity/rules/<slug>.toml` if it exists as a regular file."""
    rel = rule_rel_path(slug)
    spot = spots.find(str(project_path), rel, follows=False)
    with spots.held(spot) as folder:
        try:
            info = (
                os.stat(spot.full, follow_symlinks=False)
                if folder < 0
                else os.stat(spot.name, dir_fd=folder, follow_symlinks=False)
            )
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(info.st_mode):
            raise Refused(403, words.FILE_LEADS_OUT)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(404, words.NOT_A_FILE)
        if folder < 0:
            os.unlink(spot.full)
        else:
            os.unlink(spot.name, dir_fd=folder)
            _fsync_dir(folder)
    return True


def _check_not_symlink(spot: Spot) -> bool:
    with spots.held(spot) as folder:
        try:
            info = (
                os.stat(spot.full, follow_symlinks=False)
                if folder < 0
                else os.stat(spot.name, dir_fd=folder, follow_symlinks=False)
            )
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(info.st_mode):
            raise Refused(403, words.FILE_LEADS_OUT)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(404, words.NOT_A_FILE)
        return True


def resolve_instruction_target(project_path: str | Path, target: str | None = None) -> tuple[Spot, bool]:
    """Resolve `AGENTS.md`, or `CLAUDE.md` fallback when `AGENTS.md` is absent."""
    root = str(project_path)
    if target is not None:
        if target not in INSTRUCTION_NAMES:
            raise RuleFileError("Instruction target must be AGENTS.md or CLAUDE.md.")
        spot = spots.find(root, target, follows=False)
        return spot, _check_not_symlink(spot)
    for name in INSTRUCTION_NAMES:
        spot = spots.find(root, name, follows=False)
        if _check_not_symlink(spot):
            return spot, True
    spot = spots.find(root, INSTRUCTION_NAMES[0], follows=False)
    return spot, False


def _save_backup(backup_dir: Path, name: str, data: bytes) -> str:
    digest = rule_hash(data)[:12]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_dir / f"{stamp}-{digest}-{secrets.token_hex(4)}-{name}.bak"
    _atomic_write_private(backup_path, data)
    return str(backup_path)


def append_instruction_line(
    project_path: str | Path,
    line: str,
    *,
    target: str | None = None,
    expected_hash: Any = _UNSET,
    backup_dir: Path | None = None,
    extra_values: Values | None = None,
) -> WrittenFile:
    """Safely append a validated rule line to `AGENTS.md` or `CLAUDE.md` using atomic `disk` writes."""
    if not isinstance(line, str) or not line.strip():
        raise RuleFileError("Instruction line cannot be empty.")
    if _CONTROL_RE.search(line) is not None:
        raise RuleFileError("Instruction line contains control characters.")
    if texts.unseen(line):
        raise RuleFileError("Instruction line contains hidden or bidirectional characters.")
    clean_line = texts.as_sent(line).rstrip("\n")
    if not clean_line.strip():
        raise RuleFileError("Instruction line cannot be empty.")
    if "\n" in clean_line:
        raise RuleFileError("Instruction line must stay on one line.")
    if has_secret(clean_line):
        raise RuleSecretError("Instruction line appears to contain a secret value.")
    values = _combined_values(extra_values)
    if values is not None and values.out_of(clean_line) != clean_line:
        raise RuleSecretError("Instruction line appears to contain a secret value.")
    spot, exists = resolve_instruction_target(project_path, target)

    if exists:
        found = disk.read(spot, MAX_INSTRUCTION_BYTES)
        if found.data is None:
            raise Refused(413, words.FILE_TOO_LARGE)
        if not found.can_write:
            raise Refused(403, words.FILE_NOT_ALLOWED)
        actual_hash = rule_hash(found.data)
        if expected_hash is not _UNSET and expected_hash != actual_hash:
            raise RuleFileConflictError
        try:
            existing_text, shape = texts.read(found.data)
        except texts.NotText as exc:
            raise RuleStoreError("Instruction file cannot be read as text.") from exc
        if not existing_text:
            updated_text = f"{clean_line}\n"
        elif existing_text.endswith("\n"):
            updated_text = f"{existing_text}{clean_line}\n"
        else:
            updated_text = f"{existing_text}\n{clean_line}\n"
        new_data = texts.write(updated_text, shape, existing_text)
        if len(new_data) > MAX_INSTRUCTION_BYTES:
            raise Refused(413, words.FILE_TOO_LARGE)
        backup_path = _save_backup(backup_dir, spot.name, found.data) if backup_dir is not None else None
        try:
            disk.replace(spot, new_data, found)
        except disk.Changed as exc:
            raise RuleFileConflictError from exc
        return WrittenFile(path=spot.full, rel_path=spot.path, sha256=rule_hash(new_data), backup_path=backup_path)

    if expected_hash is not _UNSET and expected_hash is not None:
        raise RuleFileConflictError
    new_data = f"{clean_line}\n".encode("utf-8")
    try:
        disk.make(spot, new_data)
    except Refused as exc:
        if exc.status == 400 and i18n.has_key(exc.detail, "NAME_IS_TAKEN"):
            raise RuleFileConflictError from exc
        raise
    return WrittenFile(path=spot.full, rel_path=spot.path, sha256=rule_hash(new_data))


# ------------------------------------------------------------------ AES-GCM webhook secrets


class WebhookSecretStore:
    """Stores per-hook webhook secrets encrypted via `keeping.py` AES-GCM and registers them with `Nets`."""

    def __init__(
        self,
        folder: Path | str,
        *,
        key: Callable[[], bytes | None] | None = None,
        values: Values | None = None,
    ) -> None:
        self._folder = Path(folder)
        self._key_fn = key
        self._values = values if values is not None else Values()
        self._lock = threading.Lock()

    @property
    def values(self) -> Values:
        return self._values

    def _read_key_if_present(self) -> bytes | None:
        if self._key_fn is not None:
            return self._key_fn()
        return keeping.key_of_this_mac(create=False)

    def _write_key(self) -> bytes | None:
        if self._key_fn is not None:
            return self._key_fn()
        return keeping.key_of_this_mac()

    def _load_index_locked(self) -> dict[str, str]:
        index_path = self._folder / _INDEX_FILE
        if not _USE_DIR_FD:
            if not self._folder.exists():
                return {}
            if self._folder.is_symlink() or not self._folder.is_dir():
                raise RuleStoreError("Webhook secret index is corrupt.")
            try:
                data, _ = _read_regular_no_symlink(-1, index_path.name, full_path=index_path)
            except FileNotFoundError:
                return {}
        else:
            try:
                dir_fd = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            except FileNotFoundError:
                return {}
            try:
                try:
                    data, _ = _read_regular_no_symlink(dir_fd, index_path.name)
                except FileNotFoundError:
                    return {}
            finally:
                os.close(dir_fd)
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise RuleStoreError("Webhook secret index is corrupt.") from None
        if not isinstance(parsed, dict):
            raise RuleStoreError("Webhook secret index is corrupt.")
        index: dict[str, str] = {}
        for k, v in parsed.items():
            if not (isinstance(k, str) and k and isinstance(v, str) and _KEPT_ID_RE.fullmatch(v) is not None):
                raise RuleStoreError("Webhook secret index is corrupt.")
            index[k] = v
        return index

    def _save_index_locked(self, index: Mapping[str, str]) -> None:
        payload = json.dumps(dict(index), sort_keys=True, separators=(",", ":")).encode("utf-8")
        _atomic_write_private(self._folder / _INDEX_FILE, payload)

    def _unlink_blob(self, kept_id: str | None) -> None:
        if not isinstance(kept_id, str) or _KEPT_ID_RE.fullmatch(kept_id) is None:
            return
        if not _USE_DIR_FD:
            if not self._folder.is_dir() or self._folder.is_symlink():
                return
            with suppress(OSError):
                os.unlink(self._folder / kept_id)
            return
        try:
            dir_fd = os.open(self._folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return
        try:
            with suppress(OSError):
                os.unlink(kept_id, dir_fd=dir_fd)
        finally:
            os.close(dir_fd)

    def register_global(self) -> None:
        set_global_source(WEBHOOK_GLOBAL_SOURCE, self._values)

    def set_secret(self, hook_id: str, secret: str) -> None:
        if not isinstance(hook_id, str) or not hook_id:
            raise ValueError("hook_id cannot be empty.")
        if not isinstance(secret, str) or not secret:
            raise ValueError("Webhook secret cannot be empty.")
        with self._lock:
            index = self._load_index_locked()
            key = self._write_key()
            kept_id = keeping.Keeping(self._folder, key=lambda: key).keep({hook_id: secret.encode("utf-8")})
            if kept_id is None:
                raise RuleKeyUnavailableError
            old_kept_id = index.get(hook_id)
            index[hook_id] = kept_id
            try:
                self._save_index_locked(index)
            except BaseException:
                self._unlink_blob(kept_id)
                raise
            if old_kept_id and old_kept_id != kept_id:
                self._unlink_blob(old_kept_id)
            _learn_secret(self._values, secret)
            self.register_global()

    def prepare_rotation(self, hook_id: str, new_secret: str) -> tuple[str | None, str]:
        if not isinstance(hook_id, str) or not hook_id:
            raise ValueError("hook_id cannot be empty.")
        if not isinstance(new_secret, str) or not new_secret:
            raise ValueError("Webhook secret cannot be empty.")
        with self._lock:
            old_index = self._load_index_locked()
            key = self._write_key()
            kept_id = keeping.Keeping(self._folder, key=lambda: key).keep({hook_id: new_secret.encode("utf-8")})
            if kept_id is None:
                raise RuleKeyUnavailableError
            old_kept_id = old_index.get(hook_id)
            new_index = dict(old_index)
            new_index[hook_id] = kept_id
            try:
                self._save_index_locked(new_index)
            except BaseException:
                self._unlink_blob(kept_id)
                raise
            return old_kept_id, kept_id

    def rollback_rotation(self, hook_id: str, old_kept_id: str | None, new_kept_id: str) -> None:
        with self._lock:
            current = self._load_index_locked()
            if current.get(hook_id) != new_kept_id:
                return
            if old_kept_id is None:
                current.pop(hook_id, None)
            else:
                current[hook_id] = old_kept_id
            # Restore index.json before unlinking so a disk-full failure never leaves a dangling entry.
            self._save_index_locked(current)
            self._unlink_blob(new_kept_id)

    def commit_rotation(self, old_kept_id: str | None, new_kept_id: str, new_secret: str) -> None:
        with self._lock:
            if old_kept_id and old_kept_id != new_kept_id:
                self._unlink_blob(old_kept_id)
            _learn_secret(self._values, new_secret)
            self.register_global()

    def get_secret(self, hook_id: str) -> str | None:
        if not isinstance(hook_id, str) or not hook_id:
            return None
        with self._lock:
            index = self._load_index_locked()
            kept_id = index.get(hook_id)
        if kept_id is None:
            return None
        key = self._read_key_if_present()
        if key is None:
            return None
        try:
            items = keeping.Keeping(self._folder, key=lambda: key).kept(kept_id)
        except KeyError:
            return None
        raw = items.get(hook_id)
        if raw is None:
            return None
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def has_secret(self, hook_id: str) -> bool:
        if not isinstance(hook_id, str) or not hook_id:
            return False
        with self._lock:
            return hook_id in self._load_index_locked()

    def delete_secret(self, hook_id: str) -> bool:
        with self._lock:
            index = self._load_index_locked()
            kept_id = index.pop(hook_id, None)
            if kept_id is None:
                return False
            self._save_index_locked(index)
            self._unlink_blob(kept_id)
            return True

    def load_all_into_global(self) -> int:
        with self._lock:
            index = self._load_index_locked()
        loaded = 0
        if index:
            key = self._read_key_if_present()
            if key is not None:
                reader = keeping.Keeping(self._folder, key=lambda: key)
                for hook_id, kept_id in index.items():
                    try:
                        raw = reader.kept(kept_id).get(hook_id)
                        if raw is not None:
                            _learn_secret(self._values, raw.decode("utf-8"))
                            loaded += 1
                    except (KeyError, UnicodeDecodeError):
                        continue
        self.register_global()
        return loaded


# ------------------------------------------------------------------ shared journal functions


def _journal_labels(detail_json: object, detail: str | None) -> str | None:
    labels = {}
    if isinstance(detail_json, Mapping) and detail:
        clean = json.loads(detail)
        for key in ("reason", "summary", "error", "last_error"):
            if data := i18n.recipe(detail_json.get(key), clean.get(key)):
                labels[key] = data
    return json.dumps(labels) if labels else None


def _history(row: aiosqlite.Row) -> dict[str, Any]:
    item = dict(row)
    for key in ("summary", "error"):
        if key + "_json" in item:
            i18n.read_text(item, key)
    raw = item.pop("labels_json", None)
    if raw and item.get("detail_json"):
        with suppress(ValueError, AttributeError, TypeError):
            detail = json.loads(item["detail_json"])
            for key, data in json.loads(raw).items():
                if isinstance(detail.get(key), str):
                    detail[key] = i18n.render(data, detail[key])
            item["detail_json"] = json.dumps(detail, ensure_ascii=False)
    return item


async def load_open_runs(db: Database, owner_kind: str) -> list[dict[str, Any]]:
    """Return non-terminal runs for `owner_kind` with their recorded step rows."""
    kind = _check_owner_kind(owner_kind)
    marks = ", ".join("?" for _ in TERMINAL_RUN_STATES)
    async with db._connect() as conn:
        conn.row_factory = aiosqlite.Row
        await db._configure_conn(conn, synchronous="FULL")
        async with conn.execute(
            f"""
            SELECT * FROM rule_runs
            WHERE owner_kind = ? AND ended_at IS NULL AND state NOT IN ({marks})
            ORDER BY started_at ASC, rowid ASC
            """,
            [kind, *sorted(TERMINAL_RUN_STATES)],
        ) as cur:
            runs = [_history(row) for row in await cur.fetchall()]
        if not runs:
            return []
        run_ids = [str(row["run_id"]) for row in runs]
        id_marks = ", ".join("?" for _ in run_ids)
        async with conn.execute(
            f"""
            SELECT * FROM rule_step_runs
            WHERE run_id IN ({id_marks})
            ORDER BY started_at IS NULL, started_at ASC, rowid ASC
            """,
            run_ids,
        ) as cur:
            steps_by_run: dict[str, list[dict[str, Any]]] = {}
            for row in await cur.fetchall():
                item = _history(row)
                steps_by_run.setdefault(str(item["run_id"]), []).append(item)
    for run in runs:
        run["steps"] = steps_by_run.get(str(run["run_id"]), [])
    return runs


async def append_journal_event(
    db: Database,
    *,
    run_id: str,
    owner_kind: str,
    owner_id: str,
    event_kind: str,
    step_run_id: str | None = None,
    detail_json: Mapping[str, Any] | list[Any] | str | None = None,
    created_at: str | None = None,
    extra_values: Values | None = None,
) -> dict[str, Any]:
    """Append one durable, scrubbed event row to the shared `rule_journal_events` table."""
    kind = _check_owner_kind(owner_kind)
    stamp = created_at or utc_now()
    detail = _serialize_scrubbed_json(detail_json, extra_values=extra_values)
    labels = _journal_labels(detail_json, detail)

    async def _op() -> dict[str, Any]:
        async with db._connect(isolation_level=None) as conn:
            conn.row_factory = aiosqlite.Row
            await db._configure_conn(conn, synchronous="FULL")
            await conn.execute("BEGIN IMMEDIATE")
            try:
                cur = await conn.execute(
                    """
                    INSERT INTO rule_journal_events (
                        run_id, owner_kind, owner_id, step_run_id, event_kind, detail_json, created_at, labels_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (run_id, kind, owner_id, step_run_id, event_kind, detail, stamp, labels),
                )
                seq = int(cur.lastrowid)
                await conn.execute("COMMIT")
            except Exception:
                with suppress(sqlite3.OperationalError):
                    await conn.execute("ROLLBACK")
                raise
        return {
            "seq": seq,
            "run_id": run_id,
            "owner_kind": kind,
            "owner_id": owner_id,
            "step_run_id": step_run_id,
            "event_kind": event_kind,
            "detail_json": detail,
            "created_at": stamp,
        }

    return await db._run_write(_op)


# ------------------------------------------------------------------ RulesStore


class RulesStore:
    """Async durable store over the 9 rule/journal tables and encrypted webhook secret store."""

    def __init__(
        self,
        db: Database,
        *,
        secrets_dir: Path | str | None = None,
        backups_dir: Path | str | None = None,
        key: Callable[[], bytes | None] | None = None,
        webhook_values: Values | None = None,
    ) -> None:
        self.db = db
        base_dir = db.db_path.parent
        self.backups_dir = Path(backups_dir) if backups_dir is not None else base_dir / "rule-backups"
        self.secrets = WebhookSecretStore(
            secrets_dir if secrets_dir is not None else base_dir / "rule-secrets",
            key=key,
            values=webhook_values,
        )
        self._secrets_lock = asyncio.Lock()
        self.rule_added = asyncio.Event()
        self.on_rule_run: Callable[[str, str, str], None] | None = None

    def _announce_run(self, run: dict[str, Any]) -> None:
        if self.on_rule_run and run["owner_kind"] == "rule" and run["session_id"]:
            self.on_rule_run(run["session_id"], run["run_id"], run["state"] if not run["ended_at"] else "ended")

    async def start(self) -> None:
        """Load saved webhook secrets into the helper-wide `Nets` scrubber."""
        await asyncio.to_thread(self.secrets.load_all_into_global)

    # ------------------------------------------------------------------ globals

    async def get_globals(self) -> dict[str, Any]:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute("SELECT * FROM rule_globals WHERE id = 1") as cur:
                row = await cur.fetchone()
        if row is None:
            return {"id": 1, "paused_all": 0, "disk_paused": 0, "updated_at": ""}
        return dict(row)

    async def set_globals(
        self,
        *,
        paused_all: bool | None = None,
        disk_paused: bool | None = None,
    ) -> dict[str, Any]:
        now = utc_now()

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT paused_all, disk_paused FROM rule_globals WHERE id = 1"
                    ) as cur:
                        row = await cur.fetchone()
                    new_paused = int(bool(paused_all)) if paused_all is not None else (int(row[0]) if row else 0)
                    new_disk = int(bool(disk_paused)) if disk_paused is not None else (int(row[1]) if row else 0)
                    await conn.execute(
                        """
                        INSERT INTO rule_globals (id, paused_all, disk_paused, updated_at)
                        VALUES (1, ?, ?, ?)
                        ON CONFLICT (id) DO UPDATE SET
                            paused_all = excluded.paused_all,
                            disk_paused = excluded.disk_paused,
                            updated_at = excluded.updated_at
                        """,
                        (new_paused, new_disk, now),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise
            return {"id": 1, "paused_all": new_paused, "disk_paused": new_disk, "updated_at": now}

        return await self.db._run_write(_op)

    # ------------------------------------------------------------------ rules_state

    async def upsert_rule_state(
        self,
        rule_id: str,
        *,
        project_path: str,
        file_path: str,
        enabled: bool = False,
        enabled_hash: str | None = None,
        hook_id: str | None = None,
        last_cursor: str | None = None,
        next_due_at: str | None = None,
        consecutive_failures: int = 0,
        alerted_stop: bool = False,
        paused_reason: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()

        async def _op() -> dict[str, Any]:
            async with self.db._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute(
                    """
                    INSERT INTO rules_state (
                        id, project_path, file_path, enabled, enabled_hash, hook_id,
                        last_cursor, next_due_at, consecutive_failures, alerted_stop,
                        paused_reason, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        project_path = excluded.project_path,
                        file_path = excluded.file_path,
                        enabled = excluded.enabled,
                        enabled_hash = excluded.enabled_hash,
                        hook_id = excluded.hook_id,
                        last_cursor = excluded.last_cursor,
                        next_due_at = excluded.next_due_at,
                        consecutive_failures = excluded.consecutive_failures,
                        alerted_stop = excluded.alerted_stop,
                        paused_reason = excluded.paused_reason,
                        updated_at = excluded.updated_at
                    """,
                    (
                        rule_id,
                        project_path,
                        file_path,
                        int(bool(enabled)),
                        enabled_hash,
                        hook_id,
                        last_cursor,
                        next_due_at,
                        int(consecutive_failures),
                        int(bool(alerted_stop)),
                        paused_reason,
                        now,
                    ),
                )
                await conn.commit()
                async with conn.execute("SELECT * FROM rules_state WHERE id = ?", (rule_id,)) as cur:
                    row = await cur.fetchone()
                return dict(row)

        try:
            return await self.db._run_write(_op)
        finally:
            # A cancelled request can still have committed the first rule.
            self.rule_added.set()

    async def get_rule_state(self, rule_id: str) -> dict[str, Any] | None:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute("SELECT * FROM rules_state WHERE id = ?", (rule_id,)) as cur:
                row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def get_rule_state_by_hook(self, hook_id: str) -> dict[str, Any] | None:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute("SELECT * FROM rules_state WHERE hook_id = ?", (hook_id,)) as cur:
                row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def list_rule_states(self, *, project_path: str | None = None) -> list[dict[str, Any]]:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            if project_path is None:
                sql, params = "SELECT * FROM rules_state ORDER BY id ASC", ()
            else:
                sql, params = "SELECT * FROM rules_state WHERE project_path = ? ORDER BY id ASC", (project_path,)
            async with conn.execute(sql, params) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def update_rule_state(self, rule_id: str, **updates: Any) -> dict[str, Any] | None:
        allowed = {
            "project_path",
            "file_path",
            "enabled",
            "enabled_hash",
            "hook_id",
            "last_cursor",
            "next_due_at",
            "consecutive_failures",
            "alerted_stop",
            "paused_reason",
        }
        fields: dict[str, Any] = {}
        for key, value in updates.items():
            if key not in allowed:
                raise ValueError(f"Unknown rules_state field: {key!r}")
            if key in ("enabled", "alerted_stop"):
                fields[key] = int(bool(value))
            elif key == "consecutive_failures":
                fields[key] = int(value)
            else:
                fields[key] = value
        fields["updated_at"] = utc_now()

        async def _op() -> dict[str, Any] | None:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    set_clause = ", ".join(f"{col} = ?" for col in fields)
                    cur = await conn.execute(
                        f"UPDATE rules_state SET {set_clause} WHERE id = ?",
                        [*fields.values(), rule_id],
                    )
                    if not cur.rowcount:
                        await conn.execute("ROLLBACK")
                        return None
                    async with conn.execute("SELECT * FROM rules_state WHERE id = ?", (rule_id,)) as found:
                        row = await found.fetchone()
                    await conn.execute("COMMIT")
                    return dict(row) if row is not None else None
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self.db._run_write(_op)

    async def delete_rule_state(self, rule_id: str) -> dict[str, Any] | None:
        async def _op() -> dict[str, Any] | None:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute("SELECT * FROM rules_state WHERE id = ?", (rule_id,)) as cur:
                        row = await cur.fetchone()
                    if row is None:
                        await conn.execute("ROLLBACK")
                        return None
                    removed = dict(row)
                    await conn.execute("DELETE FROM rules_state WHERE id = ?", (rule_id,))
                    await conn.execute("DELETE FROM rule_pending_events WHERE rule_id = ?", (rule_id,))
                    if removed.get("hook_id"):
                        await conn.execute("DELETE FROM rule_deliveries WHERE hook_id = ?", (removed["hook_id"],))
                    await conn.execute("COMMIT")
                    return removed
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        async with self._secrets_lock:
            removed = await self.db._run_write(_op)
            if removed is not None and removed.get("hook_id"):
                await asyncio.to_thread(self.secrets.delete_secret, str(removed["hook_id"]))
            return removed

    # ------------------------------------------------------------------ runs and step runs

    async def create_run(
        self,
        *,
        run_id: str | None = None,
        owner_kind: str = "rule",
        owner_id: str,
        rule_id: str | None = None,
        trigger_kind: str,
        slot_key: str | None = None,
        session_id: str | None = None,
        copy_path: str | None = None,
        state: str = "pending",
        has_result: bool = False,
        summary: str | None = None,
        tokens_used: int = 0,
        started_at: str | None = None,
        ended_at: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        kind = _check_owner_kind(owner_kind)
        rid = run_id or uuid.uuid4().hex
        started = started_at or utc_now()
        clean_summary, label = i18n.saved_text(summary, _scrub_text(summary, extra_values))

        async def _op() -> dict[str, Any]:
            async with self.db._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute(
                    """
                    INSERT INTO rule_runs (
                        run_id, owner_kind, owner_id, rule_id, trigger_kind, slot_key,
                        session_id, copy_path, state, has_result, summary, summary_json, tokens_used,
                        started_at, ended_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        kind,
                        owner_id,
                        rule_id,
                        trigger_kind,
                        slot_key,
                        session_id,
                        copy_path,
                        state,
                        int(bool(has_result)),
                        clean_summary,
                        label,
                        int(tokens_used),
                        started,
                        ended_at,
                    ),
                )
                await conn.commit()
                async with conn.execute("SELECT * FROM rule_runs WHERE run_id = ?", (rid,)) as cur:
                    row = await cur.fetchone()
                return _history(row)

        result = await self.db._run_write(_op)
        self._announce_run(result)
        return result

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute("SELECT * FROM rule_runs WHERE run_id = ?", (run_id,)) as cur:
                row = await cur.fetchone()
        return _history(row) if row is not None else None

    async def update_run(
        self,
        run_id: str,
        *,
        extra_values: Values | None = None,
        **updates: Any,
    ) -> dict[str, Any] | None:
        allowed = {"session_id", "copy_path", "state", "has_result", "summary", "tokens_used", "ended_at"}
        fields: dict[str, Any] = {}
        for key, value in updates.items():
            if key not in allowed:
                raise ValueError(f"Unknown rule_runs field: {key!r}")
            if key == "has_result":
                fields[key] = int(bool(value))
            elif key == "tokens_used":
                fields[key] = int(value)
            elif key == "summary":
                fields[key], fields["summary_json"] = i18n.saved_text(value, _scrub_text(value, extra_values))
            else:
                fields[key] = value
        if not fields:
            return await self.get_run(run_id)

        async def _op() -> dict[str, Any] | None:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    set_clause = ", ".join(f"{col} = ?" for col in fields)
                    cur = await conn.execute(
                        f"UPDATE rule_runs SET {set_clause} WHERE run_id = ?",
                        [*fields.values(), run_id],
                    )
                    if not cur.rowcount:
                        await conn.execute("ROLLBACK")
                        return None
                    async with conn.execute("SELECT * FROM rule_runs WHERE run_id = ?", (run_id,)) as found:
                        row = await found.fetchone()
                    await conn.execute("COMMIT")
                    return _history(row) if row is not None else None
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        result = await self.db._run_write(_op)
        if result is not None:
            self._announce_run(result)
        return result

    async def list_runs(
        self,
        *,
        rule_id: str | None = None,
        owner_kind: str | None = None,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if rule_id is not None:
            clauses.append("rule_id = ?")
            params.append(rule_id)
        if owner_kind is not None:
            clauses.append("owner_kind = ?")
            params.append(_check_owner_kind(owner_kind))
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend((max(1, int(limit)), max(0, int(offset))))
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                f"SELECT * FROM rule_runs {where} ORDER BY started_at DESC, rowid DESC LIMIT ? OFFSET ?",
                params,
            ) as cur:
                return [_history(row) for row in await cur.fetchall()]

    async def load_open_runs(self, owner_kind: str) -> list[dict[str, Any]]:
        return await load_open_runs(self.db, owner_kind)

    async def begin_step(
        self,
        *,
        step_run_id: str | None = None,
        run_id: str,
        owner_kind: str = "rule",
        owner_id: str,
        step_id: str,
        attempt: int = 1,
        kind: str,
        effect: str,
        state: str = "pending",
        checkpoint_ref: str | None = None,
        payload_sha256: str | None = None,
        started_at: str | None = None,
    ) -> dict[str, Any]:
        owner = _check_owner_kind(owner_kind)
        if effect not in STEP_EFFECTS:
            raise ValueError(f"Unsupported step effect: {effect!r}")
        if not isinstance(kind, str) or not kind:
            raise ValueError("Step kind cannot be empty.")
        sid = step_run_id or uuid.uuid4().hex
        idem_key = step_idempotency_key(run_id, step_id, attempt)

        async def _op() -> dict[str, Any]:
            async with self.db._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute(
                    """
                    INSERT INTO rule_step_runs (
                        step_run_id, run_id, owner_kind, owner_id, step_id, attempt,
                        idempotency_key, kind, effect, state, side_effect_done,
                        checkpoint_ref, payload_sha256, result_json, error, started_at, ended_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, NULL, NULL, ?, NULL)
                    """,
                    (
                        sid,
                        run_id,
                        owner,
                        owner_id,
                        step_id,
                        attempt,
                        idem_key,
                        kind,
                        effect,
                        state,
                        checkpoint_ref,
                        payload_sha256,
                        started_at,
                    ),
                )
                await conn.commit()
                async with conn.execute(
                    "SELECT * FROM rule_step_runs WHERE step_run_id = ?", (sid,)
                ) as cur:
                    row = await cur.fetchone()
                return _history(row)

        return await self.db._run_write(_op)

    async def get_step(self, step_run_id: str) -> dict[str, Any] | None:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT * FROM rule_step_runs WHERE step_run_id = ?", (step_run_id,)
            ) as cur:
                row = await cur.fetchone()
        return _history(row) if row is not None else None

    async def list_steps(self, run_id: str) -> list[dict[str, Any]]:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT * FROM rule_step_runs WHERE run_id = ? ORDER BY started_at IS NULL, started_at ASC, rowid ASC",
                (run_id,),
            ) as cur:
                return [_history(row) for row in await cur.fetchall()]

    async def update_step(
        self,
        step_run_id: str,
        *,
        extra_values: Values | None = None,
        **updates: Any,
    ) -> dict[str, Any] | None:
        allowed = {
            "state",
            "side_effect_done",
            "checkpoint_ref",
            "payload_sha256",
            "result_json",
            "error",
            "started_at",
            "ended_at",
        }
        fields: dict[str, Any] = {}
        for key, value in updates.items():
            if key not in allowed:
                raise ValueError(f"Unknown rule_step_runs field: {key!r}")
            if key == "side_effect_done":
                fields[key] = int(bool(value))
            elif key == "result_json":
                scrubbed = _serialize_scrubbed_json(value, extra_values=extra_values)
                fields[key] = _cap_result_json(scrubbed)
            elif key == "error":
                fields[key], fields["error_json"] = i18n.saved_text(value, _scrub_text(value, extra_values))
            else:
                fields[key] = value
        if not fields:
            return await self.get_step(step_run_id)

        async def _op() -> dict[str, Any] | None:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    set_clause = ", ".join(f"{col} = ?" for col in fields)
                    cur = await conn.execute(
                        f"UPDATE rule_step_runs SET {set_clause} WHERE step_run_id = ?",
                        [*fields.values(), step_run_id],
                    )
                    if not cur.rowcount:
                        await conn.execute("ROLLBACK")
                        return None
                    async with conn.execute(
                        "SELECT * FROM rule_step_runs WHERE step_run_id = ?", (step_run_id,)
                    ) as found:
                        row = await found.fetchone()
                    await conn.execute("COMMIT")
                    return _history(row) if row is not None else None
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self.db._run_write(_op)

    # ------------------------------------------------------------------ journal events

    async def append_journal_event(
        self,
        *,
        run_id: str,
        owner_kind: str,
        owner_id: str,
        event_kind: str,
        step_run_id: str | None = None,
        detail_json: Mapping[str, Any] | list[Any] | str | None = None,
        created_at: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        return await append_journal_event(
            self.db,
            run_id=run_id,
            owner_kind=owner_kind,
            owner_id=owner_id,
            event_kind=event_kind,
            step_run_id=step_run_id,
            detail_json=detail_json,
            created_at=created_at,
            extra_values=extra_values,
        )

    async def list_journal_events(
        self,
        *,
        run_id: str | None = None,
        owner_kind: str | None = None,
        owner_id: str | None = None,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses = ["seq > ?"]
        params: list[Any] = [int(after_seq)]
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        if owner_kind is not None:
            clauses.append("owner_kind = ?")
            params.append(_check_owner_kind(owner_kind))
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        params.append(max(1, int(limit)))
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                f"SELECT * FROM rule_journal_events WHERE {' AND '.join(clauses)} ORDER BY seq ASC LIMIT ?",
                params,
            ) as cur:
                return [_history(row) for row in await cur.fetchall()]

    # ------------------------------------------------------------------ webhooks & deliveries

    async def rotate_webhook_secret(
        self,
        rule_id: str,
        *,
        new_secret: str | None = None,
    ) -> tuple[str, str]:
        """Store a fresh AES-GCM webhook secret and clear `rule_deliveries` for that hook."""
        async with self._secrets_lock:
            state = await self.get_rule_state(rule_id)
            if state is None:
                raise KeyError(f"Rule state not found: {rule_id}")
            old_hook_id = state.get("hook_id")
            hook_id = str(old_hook_id) if old_hook_id else generate_hook_id()
            secret = new_secret if new_secret is not None else generate_webhook_secret()
            old_kept_id, new_kept_id = await asyncio.to_thread(
                self.secrets.prepare_rotation, hook_id, secret
            )
            now = utc_now()

            async def _op() -> None:
                async with self.db._connect(isolation_level=None) as conn:
                    await self.db._configure_conn(conn, synchronous="FULL")
                    await conn.execute("BEGIN IMMEDIATE")
                    try:
                        cur = await conn.execute(
                            "UPDATE rules_state SET hook_id = ?, updated_at = ? WHERE id = ?",
                            (hook_id, now, rule_id),
                        )
                        if not cur.rowcount:
                            raise KeyError(f"Rule state not found: {rule_id}")
                        await conn.execute("DELETE FROM rule_deliveries WHERE hook_id = ?", (hook_id,))
                        await conn.execute("COMMIT")
                    except Exception:
                        with suppress(sqlite3.OperationalError):
                            await conn.execute("ROLLBACK")
                        raise

            try:
                await self.db._run_write(_op)
            except BaseException:
                await asyncio.to_thread(self.secrets.rollback_rotation, hook_id, old_kept_id, new_kept_id)
                raise
            await asyncio.to_thread(self.secrets.commit_rotation, old_kept_id, new_kept_id, secret)
            return hook_id, secret

    async def record_delivery(
        self,
        hook_id: str,
        delivery_id: str,
        *,
        received_at: str | None = None,
    ) -> bool:
        when = received_at or utc_now()

        async def _op() -> bool:
            async with self.db._connect() as conn:
                await self.db._configure_conn(conn, synchronous="FULL")
                cur = await conn.execute(
                    """
                    INSERT OR IGNORE INTO rule_deliveries (hook_id, delivery_id, received_at)
                    VALUES (?, ?, ?)
                    """,
                    (hook_id, delivery_id, when),
                )
                await conn.commit()
                return (cur.rowcount or 0) == 1

        return await self.db._run_write(_op)

    async def has_delivery(self, hook_id: str, delivery_id: str) -> bool:
        async with self.db._connect() as conn:
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT 1 FROM rule_deliveries WHERE hook_id = ? AND delivery_id = ?",
                (hook_id, delivery_id),
            ) as cur:
                return await cur.fetchone() is not None

    async def clear_deliveries(self, hook_id: str) -> int:
        async def _op() -> int:
            async with self.db._connect() as conn:
                await self.db._configure_conn(conn, synchronous="FULL")
                cur = await conn.execute("DELETE FROM rule_deliveries WHERE hook_id = ?", (hook_id,))
                await conn.commit()
                return cur.rowcount or 0

        return await self.db._run_write(_op)

    # ------------------------------------------------------------------ pending event coalescing

    async def enqueue_pending_event(
        self,
        *,
        rule_id: str,
        source: str,
        summary_json: Mapping[str, Any] | list[Any] | str,
        event_id: str | None = None,
        received_at: str | None = None,
        flush_window_seconds: int = DEFAULT_FLUSH_WINDOW_SECONDS,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        eid = event_id or uuid.uuid4().hex
        when = received_at or utc_now()
        candidate_flush = _format_utc(_parse_utc(when) + timedelta(seconds=flush_window_seconds))
        summary = _serialize_scrubbed_json(summary_json, extra_values=extra_values) or "{}"

        async def _op() -> dict[str, Any]:
            async with self.db._connect(isolation_level=None) as conn:
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        "SELECT MIN(flush_at) FROM rule_pending_events WHERE rule_id = ?",
                        (rule_id,),
                    ) as cur:
                        row = await cur.fetchone()
                    existing = str(row[0]) if row and row[0] is not None else None
                    if existing is not None:
                        flush_at = existing if _parse_utc(existing) <= _parse_utc(candidate_flush) else candidate_flush
                    else:
                        flush_at = candidate_flush
                    await conn.execute(
                        """
                        INSERT INTO rule_pending_events (
                            id, rule_id, source, summary_json, received_at, flush_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (eid, rule_id, source, summary, when, flush_at),
                    )
                    await conn.execute("COMMIT")
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise
            return {
                "id": eid,
                "rule_id": rule_id,
                "source": source,
                "summary_json": summary,
                "received_at": when,
                "flush_at": flush_at,
            }

        return await self.db._run_write(_op)

    async def due_pending_rule_ids(self, *, now: str | None = None) -> list[str]:
        cutoff = now or utc_now()
        async with self.db._connect() as conn:
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT DISTINCT rule_id FROM rule_pending_events WHERE flush_at <= ? ORDER BY rule_id ASC",
                (cutoff,),
            ) as cur:
                return [str(row[0]) for row in await cur.fetchall()]

    async def drain_pending_events(
        self,
        rule_id: str,
        *,
        max_batch: int = DEFAULT_BATCH_LIMIT,
        now: str | None = None,
    ) -> list[dict[str, Any]]:
        cutoff = now or utc_now()
        limit = max(1, int(max_batch))

        async def _op() -> list[dict[str, Any]]:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    async with conn.execute(
                        """
                        SELECT * FROM rule_pending_events
                        WHERE rule_id = ? AND flush_at <= ?
                        ORDER BY received_at ASC, rowid ASC
                        LIMIT ?
                        """,
                        (rule_id, cutoff, limit),
                    ) as cur:
                        rows = [dict(row) for row in await cur.fetchall()]
                    if rows:
                        ids = [str(row["id"]) for row in rows]
                        marks = ", ".join("?" for _ in ids)
                        await conn.execute(
                            f"DELETE FROM rule_pending_events WHERE id IN ({marks})",
                            ids,
                        )
                    await conn.execute("COMMIT")
                    return rows
                except Exception:
                    with suppress(sqlite3.OperationalError):
                        await conn.execute("ROLLBACK")
                    raise

        return await self.db._run_write(_op)

    # ------------------------------------------------------------------ suggestions and dismissals

    async def create_suggestion(
        self,
        *,
        suggestion_id: str | None = None,
        source: str,
        project_path: str,
        fingerprint: str | None = None,
        target: str,
        sentence: str,
        draft_content: str,
        evidence_json: Mapping[str, Any] | list[Any] | str,
        status: str = "pending",
        last_offered_at: str | None = None,
        snooze_until: str | None = None,
        created_at: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        if status not in SUGGESTION_STATUSES:
            raise ValueError(f"Unsupported suggestion status: {status!r}")
        sid = suggestion_id or uuid.uuid4().hex
        when = created_at or utc_now()
        clean_sentence = _scrub_text(sentence, extra_values) or ""
        clean_draft = _scrub_text(draft_content, extra_values) or ""
        clean_evidence = _serialize_scrubbed_json(evidence_json, extra_values=extra_values) or "{}"

        async def _op() -> dict[str, Any]:
            async with self.db._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute(
                    """
                    INSERT INTO rule_suggestions (
                        id, source, project_path, fingerprint, target, sentence,
                        draft_content, evidence_json, status, last_offered_at,
                        snooze_until, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        source,
                        project_path,
                        fingerprint,
                        target,
                        clean_sentence,
                        clean_draft,
                        clean_evidence,
                        status,
                        last_offered_at,
                        snooze_until,
                        when,
                    ),
                )
                await conn.commit()
                async with conn.execute("SELECT * FROM rule_suggestions WHERE id = ?", (sid,)) as cur:
                    row = await cur.fetchone()
                return dict(row)

        return await self.db._run_write(_op)

    async def get_suggestion(self, suggestion_id: str) -> dict[str, Any] | None:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT * FROM rule_suggestions WHERE id = ?", (suggestion_id,)
            ) as cur:
                row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def list_suggestions(
        self,
        *,
        project_path: str | None = None,
        status: str | None = "pending",
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_path is not None:
            clauses.append("project_path = ?")
            params.append(project_path)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                f"SELECT * FROM rule_suggestions {where} ORDER BY created_at ASC, rowid ASC",
                params,
            ) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def update_suggestion(
        self,
        suggestion_id: str,
        *,
        extra_values: Values | None = None,
        **updates: Any,
    ) -> dict[str, Any] | None:
        allowed = {"sentence", "draft_content", "evidence_json", "status", "last_offered_at", "snooze_until"}
        fields: dict[str, Any] = {}
        for key, value in updates.items():
            if key not in allowed:
                raise ValueError(f"Unknown rule_suggestions field: {key!r}")
            if key == "status" and value not in SUGGESTION_STATUSES:
                raise ValueError(f"Unsupported suggestion status: {value!r}")
            if key in ("sentence", "draft_content"):
                fields[key] = _scrub_text(value, extra_values)
            elif key == "evidence_json":
                fields[key] = _serialize_scrubbed_json(value, extra_values=extra_values)
            else:
                fields[key] = value
        if not fields:
            return await self.get_suggestion(suggestion_id)

        async def _op() -> dict[str, Any] | None:
            async with self.db._connect(isolation_level=None) as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    set_clause = ", ".join(f"{col} = ?" for col in fields)
                    cur = await conn.execute(
                        f"UPDATE rule_suggestions SET {set_clause} WHERE id = ?",
                        [*fields.values(), suggestion_id],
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

        return await self.db._run_write(_op)

    async def save_dismissal(
        self,
        *,
        project_path: str,
        fingerprint: str,
        pattern_json: Mapping[str, Any] | list[Any] | str,
        reason: str,
        snooze_until: str | None = None,
        created_at: str | None = None,
        extra_values: Values | None = None,
    ) -> dict[str, Any]:
        when = created_at or utc_now()
        clean_pattern = _serialize_scrubbed_json(pattern_json, extra_values=extra_values) or "{}"

        async def _op() -> dict[str, Any]:
            async with self.db._connect() as conn:
                conn.row_factory = aiosqlite.Row
                await self.db._configure_conn(conn, synchronous="FULL")
                await conn.execute(
                    """
                    INSERT INTO rule_dismissals (
                        project_path, fingerprint, pattern_json, reason, snooze_until, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT (project_path, fingerprint) DO UPDATE SET
                        pattern_json = excluded.pattern_json,
                        reason = excluded.reason,
                        snooze_until = excluded.snooze_until,
                        created_at = excluded.created_at
                    """,
                    (project_path, fingerprint, clean_pattern, reason, snooze_until, when),
                )
                await conn.commit()
                async with conn.execute(
                    "SELECT * FROM rule_dismissals WHERE project_path = ? AND fingerprint = ?",
                    (project_path, fingerprint),
                ) as cur:
                    row = await cur.fetchone()
                return dict(row)

        return await self.db._run_write(_op)

    async def get_dismissal(self, project_path: str, fingerprint: str) -> dict[str, Any] | None:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            async with conn.execute(
                "SELECT * FROM rule_dismissals WHERE project_path = ? AND fingerprint = ?",
                (project_path, fingerprint),
            ) as cur:
                row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def list_dismissals(self, project_path: str | None = None) -> list[dict[str, Any]]:
        async with self.db._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await self.db._configure_conn(conn, synchronous="FULL")
            if project_path is None:
                sql, params = "SELECT * FROM rule_dismissals ORDER BY project_path ASC, fingerprint ASC", ()
            else:
                sql, params = (
                    "SELECT * FROM rule_dismissals WHERE project_path = ? ORDER BY fingerprint ASC",
                    (project_path,),
                )
            async with conn.execute(sql, params) as cur:
                return [dict(row) for row in await cur.fetchall()]

    async def delete_dismissal(self, project_path: str, fingerprint: str) -> bool:
        async def _op() -> bool:
            async with self.db._connect() as conn:
                await self.db._configure_conn(conn, synchronous="FULL")
                cur = await conn.execute(
                    "DELETE FROM rule_dismissals WHERE project_path = ? AND fingerprint = ?",
                    (project_path, fingerprint),
                )
                await conn.commit()
                return (cur.rowcount or 0) > 0

        return await self.db._run_write(_op)
