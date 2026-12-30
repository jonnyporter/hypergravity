"""Collects a bounded snapshot of safe project text files for speculative lookup."""

from __future__ import annotations

import asyncio
import os
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

from ..platform import at, is_elsewhere

try:
    from .. import project_text
    from ..files.spots import Refused, Spot, held, parts_of, true_folder
except ImportError:  # Windows before files/disk.py is ported
    project_text = None  # type: ignore[assignment]
    Refused = OSError  # type: ignore[assignment,misc]
    Spot = held = parts_of = true_folder = None  # type: ignore[assignment]

MAX_FILES = 200
MAX_TOTAL_BYTES = 1_500_000
_PROJECT_MOST = 2_000_000
_FALLBACK_MAX_FILE_BYTES = 256 * 1024
_FALLBACK_BINARY_SAMPLE = 8192
_SKIP_DIRS = frozenset({".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".mypy_cache", ".pytest_cache"})


def _read_one(root: str, rel: str, max_bytes: int) -> str | None:
    """Reads one regular local text file under `root` without following symlinks."""
    try:
        parts = parts_of(root, rel)
    except Refused:
        return None
    if not parts:
        return None
    if sys.platform == "win32" or project_text is None:
        try:
            base_dir = Path(root).resolve()
            target = (base_dir.joinpath(*parts)).resolve()
            if not target.is_relative_to(base_dir) or target.is_symlink():
                return None
            about = target.stat()
            if not stat.S_ISREG(about.st_mode) or about.st_size > max_bytes:
                return None
            raw = target.read_bytes()
        except OSError:
            return None
    else:
        spot = Spot(root, "/".join(parts))
        try:
            with held(spot) as folder:
                seen = at.stat(spot.name, dir_fd=folder, follow_symlinks=False)
                if not stat.S_ISREG(seen.st_mode) or is_elsewhere(seen):
                    return None
                fd = at.open(spot.name, os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW, dir_fd=folder)
                try:
                    about = os.fstat(fd)
                    if not stat.S_ISREG(about.st_mode) or is_elsewhere(about):
                        return None
                    if about.st_size > max_bytes:
                        return None
                    pieces: list[bytes] = []
                    left = max_bytes + 1
                    while left > 0 and (piece := os.read(fd, min(left, 1 << 16))):
                        pieces.append(piece)
                        left -= len(piece)
                    raw = b"".join(pieces)
                finally:
                    os.close(fd)
        except (Refused, OSError):
            return None
    sample = project_text._BINARY_SAMPLE if project_text is not None else _FALLBACK_BINARY_SAMPLE
    if len(raw) > max_bytes or b"\x00" in raw[:sample]:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read_many(root: str, paths: Sequence[str]) -> list[tuple[str, str]]:
    files: list[tuple[str, str]] = []
    total = 0
    per_file = project_text._MAX_FILE_BYTES if project_text is not None else _FALLBACK_MAX_FILE_BYTES
    for rel in paths:
        if len(files) >= MAX_FILES or total >= MAX_TOTAL_BYTES:
            break
        remaining = MAX_TOTAL_BYTES - total
        text = _read_one(root, rel, min(per_file, remaining))
        if not text:
            continue
        files.append((rel, text))
        total += len(text.encode("utf-8"))
    return files


def _collect_fallback(workspace: str) -> list[tuple[str, str]]:
    base_dir = Path(workspace).resolve()
    if not base_dir.is_dir():
        return []
    files: list[tuple[str, str]] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(base_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            if len(files) >= MAX_FILES or total >= MAX_TOTAL_BYTES:
                return files
            candidate = Path(dirpath) / fname
            try:
                if candidate.is_symlink():
                    continue
                resolved = candidate.resolve()
                if not resolved.is_relative_to(base_dir):
                    continue
                size = resolved.stat().st_size
                remaining = MAX_TOTAL_BYTES - total
                if size <= 0 or size > min(_FALLBACK_MAX_FILE_BYTES, remaining):
                    continue
                raw = resolved.read_bytes()
                if b"\x00" in raw[:_FALLBACK_BINARY_SAMPLE]:
                    continue
                text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
                rel = resolved.relative_to(base_dir).as_posix()
                files.append((rel, text))
                total += len(text.encode("utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
    return files


async def collect(workspace: str) -> list[tuple[str, str]]:
    """Returns up to MAX_FILES / MAX_TOTAL_BYTES of safe readable project files."""
    if not workspace:
        return []
    if project_text is None or true_folder is None:
        return await asyncio.to_thread(_collect_fallback, workspace)
    try:
        root = await asyncio.to_thread(true_folder, workspace)
        base = await project_text.base_of(root, most=_PROJECT_MOST)
        return await asyncio.to_thread(_read_many, root, list(base.versions))
    except (Refused, OSError, ValueError):
        return []
