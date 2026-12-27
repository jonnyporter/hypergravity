"""Guards checked outside the model. They help before they stop: a model that goes in circles is told so
several times first, an emptied file is only named (and kept), and only a full disk ends work at once.
Silence is never a reason to stop."""

from __future__ import annotations

import hashlib
import math
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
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


class GuardSettings(BaseModel):
    """Thresholds for the guards, with validated bounds matching docs/plan/limits.md."""

    # How often the same error, or the same steps with the same results, come back before the model is told.
    same_error_limit: int = Field(default=4, ge=2, le=20)
    emptied_min_lines: int = Field(default=200, ge=20, le=5000)
    emptied_min_bytes: int = Field(default=8192, ge=512, le=1048576)
    # Only when so little is left that the Mac itself gets into trouble.
    min_free_disk_gb: float = Field(default=2.0, ge=0.5, le=50.0)

    _allow_empty: bool = False

    def allowing_empty_files(self) -> GuardSettings:
        settings = self.model_copy()
        settings._allow_empty = True
        return settings


# So often a model is told that it goes in circles. When it still does after that, the work ends.
NOTES_BEFORE_STOP = 3
# A cycle of this many different steps is a circle too.
_LONGEST_CYCLE = 3
# A step that took this long waited for something, such as a build. Looking again is no circle.
_WAITING_SECONDS = 20.0


@dataclass(frozen=True)
class Stuck:
    """What a step that came back leads to: a note to the model, or the end of the work."""

    times: int
    error: bool
    guard: Guard | None = None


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
    """Tracks the guards for one session run."""

    def __init__(
        self,
        settings: GuardSettings | None = None,
        *,
        saved: bool = True,
        workspace: str | Path | None = None,
        free_disk: Callable[[str | Path], float | None] = free_disk_gb,
        now_iso: Callable[[], str] = _utc_now,
    ) -> None:
        self.settings = settings or GuardSettings()
        self.saved = saved
        self._workspace = workspace
        self._free_disk = free_disk
        self._now_iso = now_iso
        self._error_counts: dict[str, int] = {}
        self._recent: list[str] = []
        self._circle_notes: dict[frozenset[str], int] = {}

    def record_step(
        self,
        tool_name: str,
        arguments: str,
        output: str,
        *,
        failed: bool,
        seconds: float = 0.0,
        mark: str = "",
    ) -> Stuck | None:
        """Look at one finished step. Equal errors are counted until a file changes; equal calls with equal
        results, one or a cycle of two or three, make a circle. Different calls never do."""
        limit = self.settings.same_error_limit
        if not failed and tool_name in ("edit_file", "write_file"):
            self._error_counts.clear()
        if not failed and seconds >= _WAITING_SECONDS:
            self._recent.clear()
            return None
        raw = f"{tool_name}\0{arguments}\0{failed}\0{mark}\0{normalize_error(output)}"
        self._recent.append(hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest())
        del self._recent[: -_LONGEST_CYCLE * limit]

        if failed:
            sig = error_signature(tool_name, output)
            count = self._error_counts.get(sig, 0) + 1
            self._error_counts[sig] = count
            if count % limit == 0:
                self._recent.clear()
                return self._stuck("same_error", count, error=True, over=count > limit * NOTES_BEFORE_STOP)

        for length in range(1, _LONGEST_CYCLE + 1):
            tail = self._recent[-length * limit :]
            if len(tail) == length * limit and all(tail[i] == tail[i % length] for i in range(len(tail))):
                key = frozenset(tail)
                notes = self._circle_notes.get(key, 0) + 1
                self._circle_notes[key] = notes
                self._recent.clear()
                return self._stuck("no_progress", notes * limit, error=False, over=notes > NOTES_BEFORE_STOP)
        return None

    def _stuck(self, kind: GuardKind, times: int, *, error: bool, over: bool) -> Stuck:
        guard = Guard(kind=kind, count=times, at=self._now_iso(), saved=self.saved) if over else None
        return Stuck(times=times, error=error, guard=guard)

    def check_disk(self, free_gb: float | None = None, *, at: str | None = None) -> Guard | None:
        """Whether so little disk space is left that the Mac gets into trouble. What one run uses does not count."""
        reading = free_gb
        if reading is None:
            if self._workspace is None:
                return None
            reading = self._free_disk(self._workspace)
        if reading is None or reading >= self.settings.min_free_disk_gb:
            return None
        # Floor to tenths so values just under the limit never display as meeting it.
        free_tenths = math.floor((max(0.0, reading) + _EPS) * 10) / 10
        return Guard(
            kind="disk_low", count=0, at=at or self._now_iso(), saved=self.saved, free_gb=free_tenths
        )

    def reset(self, kind: GuardKind | None = None) -> None:
        """Start counting again, for one kind of guard or for all."""
        if kind in (None, "same_error"):
            self._error_counts.clear()
        if kind in (None, "no_progress"):
            self._recent.clear()
            self._circle_notes.clear()
