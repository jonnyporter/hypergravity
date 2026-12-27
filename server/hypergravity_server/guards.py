"""Stop guards checked outside the model: repeated errors, no progress, stalls, emptied files, and low disk space."""

from __future__ import annotations

import hashlib
import math
import re
import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from . import words
from .models import GuardKind
from .work_details import Guard

_GIB = 1024**3
_EPS = 1e-9

_UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
_ISO_TIME_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:z|[+-]\d{2}:?\d{2})?\b")
_CLOCK_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\b")
_HEX_RE = re.compile(r"\b0x[0-9a-f]{4,}\b")
_PID_RE = re.compile(r"\bpid[=:\s]+\d+\b")
_DURATION_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|sec|secs|seconds|s)\b")


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _state_hash(fingerprint: str) -> str:
    return hashlib.sha256(fingerprint.encode("utf-8", errors="replace")).hexdigest()


class GuardSettings(BaseModel):
    """Thresholds for stop guards, with validated bounds matching docs/plan/limits.md."""

    same_error_limit: int = Field(default=4, ge=2, le=20)
    no_progress_turns: int = Field(default=7, ge=3, le=30)
    no_progress_share: float = Field(default=0.05, ge=0.01, le=0.50)
    stall_seconds: int = Field(default=180, ge=60, le=1800)
    emptied_min_lines: int = Field(default=200, ge=20, le=5000)
    emptied_min_bytes: int = Field(default=8192, ge=512, le=1048576)
    min_free_disk_gb: float = Field(default=2.0, ge=0.5, le=50.0)
    max_run_disk_drop_gb: float = Field(default=5.0, ge=1.0, le=100.0)

    _allow_empty: bool = False

    def allowing_empty_files(self) -> GuardSettings:
        settings = self.model_copy()
        settings._allow_empty = True
        return settings


class FileEmptiedError(ValueError):
    """Raised before a local write truncates a large file to empty or nearly empty."""

    def __init__(self, message: str, *, guard: Guard) -> None:
        super().__init__(message)
        self.guard = guard


def normalize_error(text: str) -> str:
    """Fold volatile tokens so repeated failures produce the same signature."""
    cleaned = words.strip_escapes(text).lower()
    cleaned = _UUID_RE.sub("<id>", cleaned)
    cleaned = _ISO_TIME_RE.sub("<time>", cleaned)
    cleaned = _CLOCK_TIME_RE.sub("<time>", cleaned)
    cleaned = _HEX_RE.sub("<hex>", cleaned)
    cleaned = _PID_RE.sub("pid=<n>", cleaned)
    cleaned = _DURATION_RE.sub("<dur>", cleaned)
    return " ".join(cleaned.split())


def error_signature(tool_name: str, text: str) -> str:
    """Hash the tool name and normalized error so raw error text is never retained."""
    raw = f"{tool_name.strip().lower()}\0{normalize_error(text)}"
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()


def free_disk_gb(path: str | Path) -> float | None:
    """Free space in GiB for the volume holding `path`, or None if unreadable."""
    try:
        current = Path(path).expanduser()
        while not current.exists() and current != current.parent:
            current = current.parent
        return shutil.disk_usage(current).free / _GIB
    except OSError:
        return None


def check_file_emptied(
    path: str,
    old_data: bytes,
    new_data: bytes,
    *,
    settings: GuardSettings | None = None,
    saved: bool = True,
    before: bool = True,
    at: str | None = None,
) -> Guard | None:
    """Return a `file_emptied` guard when overwriting `old_data` with `new_data` wipes a large file."""
    cfg = settings or GuardSettings()
    if cfg._allow_empty:
        return None
    old_bytes = len(old_data)
    new_bytes = len(new_data)
    old_lines = len(old_data.splitlines())
    new_lines = len(new_data.splitlines())
    was_large_lines = old_lines >= cfg.emptied_min_lines
    was_large_bytes = old_bytes >= cfg.emptied_min_bytes
    if not (was_large_lines or was_large_bytes):
        return None

    def tripped() -> Guard:
        return Guard(
            kind="file_emptied",
            count=old_lines,
            at=at or _utc_now(),
            file=path,
            saved=saved,
            before=before,
        )

    if not new_data.strip():
        return tripped()
    # Proportional thresholds keep large single-line and multi-line wipes blocked while allowing same-size reformats.
    if old_bytes > 0 and new_bytes <= max(16, int(old_bytes * 0.05)):
        return tripped()
    if was_large_lines and new_lines <= max(1, int(old_lines * 0.05)) and new_bytes <= int(old_bytes * 0.10):
        return tripped()
    return None


def emptied_message(
    path: str,
    old_data: bytes,
    new_data: bytes,
    *,
    settings: GuardSettings | None = None,
) -> str:
    """Plain refusal message without including any content from either buffer."""
    cfg = settings or GuardSettings()
    old_lines = len(old_data.splitlines())
    if old_lines >= cfg.emptied_min_lines:
        return words.guard_blocked_write_lines(path, old_lines, len(new_data.splitlines()))
    return words.guard_blocked_write_bytes(path, len(old_data), len(new_data))


def reject_emptying_write(
    path: str,
    old_data: bytes,
    new_data: bytes,
    *,
    settings: GuardSettings | None = None,
    saved: bool = True,
    at: str | None = None,
) -> None:
    """Raise `FileEmptiedError` before modifying a file when the write would empty it."""
    cfg = settings or GuardSettings()
    guard = check_file_emptied(path, old_data, new_data, settings=cfg, saved=saved, before=True, at=at)
    if guard is not None:
        raise FileEmptiedError(emptied_message(path, old_data, new_data, settings=cfg), guard=guard)


class SessionGuard:
    """Tracks the five stop guards for one session run."""

    def __init__(
        self,
        settings: GuardSettings | None = None,
        *,
        saved: bool = True,
        workspace: str | Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        free_disk: Callable[[str | Path], float | None] = free_disk_gb,
        now_iso: Callable[[], str] = _utc_now,
    ) -> None:
        self.settings = settings or GuardSettings()
        self.saved = saved
        self._workspace = workspace
        self._clock = clock
        self._free_disk = free_disk
        self._now_iso = now_iso
        self._error_counts: dict[str, int] = {}
        self._turns_without_progress = 0
        self._seen_states: set[str] = set()
        self._last_state: str | None = None
        self._progress_limit_used: float | None = None
        self._last_limit_used: float | None = None
        self._last_activity = self._clock()
        self._start_free_gb: float | None = None

    def set_baseline(
        self,
        state_fingerprint: str | None = None,
        *,
        limit_used: float | None = None,
        free_gb: float | None = None,
    ) -> None:
        """Seed initial state, limit share, and free disk space before the first turn."""
        if state_fingerprint is not None:
            digest = _state_hash(state_fingerprint)
            self._seen_states = {digest}
            self._last_state = digest
        if limit_used is not None:
            self._progress_limit_used = limit_used
            self._last_limit_used = limit_used
        if free_gb is not None:
            self._start_free_gb = free_gb

    def record_activity(self, now: float | None = None) -> None:
        """Note live output or tool progress to push back the stall timer."""
        self._last_activity = self._clock() if now is None else now

    def record_error(
        self, tool_name: str, error_text: str, *, at: str | None = None
    ) -> Guard | None:
        """Count a tool failure under its normalized signature."""
        sig = error_signature(tool_name, error_text)
        count = self._error_counts.get(sig, 0) + 1
        self._error_counts[sig] = count
        if count >= self.settings.same_error_limit:
            return Guard(kind="same_error", count=count, at=at or self._now_iso(), saved=self.saved)
        return None

    def record_turn(
        self,
        *,
        made_progress: bool = False,
        state_fingerprint: str | None = None,
        limit_used: float | None = None,
        at: str | None = None,
    ) -> Guard | None:
        """Record one turn and check turn-count and limit-share no-progress stops."""
        progressed = made_progress
        seeded_first_state = False
        if state_fingerprint is not None:
            digest = _state_hash(state_fingerprint)
            is_first = not self._seen_states
            is_new = digest not in self._seen_states
            self._seen_states.add(digest)
            self._last_state = digest
            if is_first:
                seeded_first_state = True
            elif is_new:
                progressed = True

        if progressed:
            self._turns_without_progress = 0
            self._progress_limit_used = limit_used
            if limit_used is not None:
                self._last_limit_used = limit_used
            return None

        self._turns_without_progress += 1
        share_tripped = False
        if limit_used is not None:
            self._last_limit_used = limit_used
            # A lower reading or the first observed state restarts the share baseline.
            if (
                seeded_first_state
                or self._progress_limit_used is None
                or limit_used < self._progress_limit_used
            ):
                self._progress_limit_used = limit_used
            elif limit_used - self._progress_limit_used >= self.settings.no_progress_share - _EPS:
                share_tripped = True

        if share_tripped or self._turns_without_progress >= self.settings.no_progress_turns:
            return Guard(
                kind="no_progress",
                count=self._turns_without_progress,
                at=at or self._now_iso(),
                saved=self.saved,
            )
        return None

    def check_stall(self, now: float | None = None, *, at: str | None = None) -> Guard | None:
        """Return a `stall` guard once silence meets or exceeds `stall_seconds`."""
        current = self._clock() if now is None else now
        elapsed = current - self._last_activity
        if elapsed >= self.settings.stall_seconds:
            seconds = int(elapsed)
            return Guard(
                kind="stall",
                count=seconds,
                seconds=seconds,
                at=at or self._now_iso(),
                saved=self.saved,
            )
        return None

    def check_write(
        self,
        path: str,
        old_data: bytes,
        new_data: bytes,
        *,
        before: bool = True,
        at: str | None = None,
    ) -> Guard | None:
        """Check whether a file change empties a large file."""
        return check_file_emptied(
            path,
            old_data,
            new_data,
            settings=self.settings,
            saved=self.saved,
            before=before,
            at=at or self._now_iso(),
        )

    def check_disk(self, free_gb: float | None = None, *, at: str | None = None) -> Guard | None:
        """Check free disk space floor and per-run drop."""
        reading = free_gb
        if reading is None:
            if self._workspace is None:
                return None
            reading = self._free_disk(self._workspace)
        if reading is None:
            return None
        if self._start_free_gb is None:
            self._start_free_gb = reading
        drop_gb = self._start_free_gb - reading
        below_floor = reading < self.settings.min_free_disk_gb
        if below_floor or drop_gb >= self.settings.max_run_disk_drop_gb:
            # Floor to tenths so values just under the limit never display as meeting it.
            free_tenths = math.floor((max(0.0, reading) + _EPS) * 10) / 10
            drop_tenths = None if below_floor else math.floor((max(0.0, drop_gb) + _EPS) * 10) / 10
            return Guard(
                kind="disk_low",
                count=0,
                at=at or self._now_iso(),
                saved=self.saved,
                free_gb=free_tenths,
                drop_gb=drop_tenths,
            )
        return None

    def reset(self, kind: GuardKind | None = None) -> None:
        """Reset one tripped guard counter, or all counters when `kind` is None."""
        if kind in (None, "same_error"):
            self._error_counts.clear()
        if kind in (None, "no_progress"):
            self._turns_without_progress = 0
            self._progress_limit_used = None if kind is None else self._last_limit_used
            self._seen_states = {self._last_state} if self._last_state is not None else set()
            if kind is None:
                self._last_limit_used = None
        if kind in (None, "stall"):
            self._last_activity = self._clock()
        if kind in (None, "disk_low"):
            self._start_free_gb = None
