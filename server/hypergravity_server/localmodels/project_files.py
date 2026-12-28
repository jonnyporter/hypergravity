"""Collects a bounded snapshot of safe project text files for speculative lookup."""

from __future__ import annotations

import asyncio
import os
import stat
from collections.abc import Sequence

from .. import project_text
from ..files.spots import Refused, Spot, held, parts_of, true_folder

MAX_FILES = 200
MAX_TOTAL_BYTES = 1_500_000
_PROJECT_MOST = 2_000_000


def _read_one(root: str, rel: str, max_bytes: int) -> str | None:
    """Reads one regular local text file under `root` without following symlinks."""
    try:
        parts = parts_of(root, rel)
    except Refused:
        return None
    if not parts:
        return None
    spot = Spot(root, "/".join(parts))
    try:
        with held(spot) as folder:
            seen = os.stat(spot.name, dir_fd=folder, follow_symlinks=False)
            if not stat.S_ISREG(seen.st_mode) or (getattr(seen, "st_flags", 0) & project_text._IS_ELSEWHERE):
                return None
            fd = os.open(spot.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
            try:
                about = os.fstat(fd)
                if not stat.S_ISREG(about.st_mode) or (getattr(about, "st_flags", 0) & project_text._IS_ELSEWHERE):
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
    if len(raw) > max_bytes or b"\x00" in raw[: project_text._BINARY_SAMPLE]:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read_many(root: str, paths: Sequence[str]) -> list[tuple[str, str]]:
    files: list[tuple[str, str]] = []
    total = 0
    per_file = project_text._MAX_FILE_BYTES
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


async def collect(workspace: str) -> list[tuple[str, str]]:
    """Returns up to MAX_FILES / MAX_TOTAL_BYTES of safe readable project files."""
    if not workspace:
        return []
    try:
        root = await asyncio.to_thread(true_folder, workspace)
        base = await project_text.base_of(root, most=_PROJECT_MOST)
        return await asyncio.to_thread(_read_many, root, list(base.versions))
    except (Refused, OSError, ValueError):
        return []
