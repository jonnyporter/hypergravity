"""Read the two trees, including files absent from the working copy."""

from __future__ import annotations

import ast
import os
import re
import subprocess
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from ..starting import quietly
from .types import Line

_EXTRA_ENV: ContextVar[dict[str, str] | None] = ContextVar("reading_extra_env", default=None)


@contextmanager
def with_env(extra: dict[str, str] | None) -> Iterator[None]:
    """Run Git commands inside this block with extra environment variables."""
    if not extra:
        yield
        return
    current = _EXTRA_ENV.get()
    merged = {**(current or {}), **extra}
    token = _EXTRA_ENV.set(merged)
    try:
        yield
    finally:
        _EXTRA_ENV.reset(token)


def git(project: Path, *args: str, data: bytes = b"") -> bytes:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"}
    if extra := _EXTRA_ENV.get():
        env.update(extra)
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", *args],
        cwd=project,
        env=env,
        input=data, capture_output=True, check=True, timeout=15, **quietly(),
    ).stdout


@dataclass
class Changes:
    before: dict[str, tuple[str, ...]] = field(default_factory=dict)
    after: dict[str, tuple[str, ...]] = field(default_factory=dict)
    hunks: list[tuple[list[Line], list[Line]]] = field(default_factory=list)
    _trees: dict[tuple[str, ...], ast.Module | None] = field(default_factory=dict)

    def tree(self, lines: tuple[str, ...]) -> ast.Module | None:
        """Share parsed Python only for the duration of this review."""
        if lines not in self._trees:
            try:
                self._trees[lines] = ast.parse("\n".join(lines))
            except (SyntaxError, ValueError, RecursionError):
                self._trees[lines] = None
        return self._trees[lines]


def _blobs(project: Path, objects: set[bytes]) -> dict[bytes, tuple[str, ...]]:
    if not objects:
        return {}
    data = git(project, "cat-file", "--batch", data=b"".join(oid + b"\n" for oid in objects))
    blobs = {}
    start = 0
    while start < len(data):
        header = data.index(b"\n", start)
        oid, _, size = data[start:header].split()
        end = header + 1 + int(size)
        body = data[header + 1:end]
        # Git counts only LF as a line boundary.
        blobs[oid] = () if not body or b"\0" in body[:8000] else tuple(
            body.removesuffix(b"\n").decode("utf8", "replace").split("\n")
        )
        start = end + 1
    return blobs


def _lines(path: str, files: dict[str, tuple[str, ...]], start: bytes, size: bytes | None) -> list[Line]:
    first = int(start)
    source = files.get(path, ())
    return [
        Line(path, number, source[number - 1])
        for number in range(first, first + int(size or 1)) if 1 <= number <= len(source)
    ]


def changes(
    project: Path,
    base: str,
    head: str,
    only: Collection[str] | None = None,
    ignore: Callable[[str], bool] | None = None,
) -> Changes:
    only_set = set(only) if only is not None else None
    if only_set is not None and not only_set:
        return Changes()
    # NUL-terminated raw records give us literal paths and blob ids. Only read
    # hunk coordinates from the patch, never quoted names or source text.
    data = git(
        project, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames",
        "--raw", "-z", "--no-abbrev", "--patch", "--unified=0", "--inter-hunk-context=0",
        "--end-of-options", base + "^{tree}", head + "^{tree}", "--",
    )
    result = Changes()
    if not data:
        return result
    raw, _, patch = data.partition(b"\0\0")
    records = iter(raw.split(b"\0"))
    paths = []
    files = []
    kept: set[str] = set()
    for entry, name in zip(records, records):
        path = os.fsdecode(name)
        mode, new_mode, old, new, status = entry[1:].split()
        # Type changes have separate removal and addition patches.
        paths.extend([path] * (2 if status == b"T" else 1))
        if (only_set is not None and path not in only_set) or (ignore is not None and ignore(path)):
            continue
        kept.add(path)
        if mode != b"000000":
            files.append((result.before, path, old if mode != b"160000" else b""))
        if new_mode != b"000000":
            files.append((result.after, path, new if new_mode != b"160000" else b""))
    if not kept:
        return result
    blobs = _blobs(project, {oid for _, _, oid in files if oid})
    for side, path, oid in files:
        side[path] = blobs.get(oid, ())
    names = iter(paths)
    path = ""
    for match in re.finditer(rb"(?m)^diff --git |^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", patch):
        if match[1] is None:
            path = next(names)
        elif path in kept:
            result.hunks.append((
                _lines(path, result.before, match[1], match[2]),
                _lines(path, result.after, match[3], match[4]),
            ))
    return result
