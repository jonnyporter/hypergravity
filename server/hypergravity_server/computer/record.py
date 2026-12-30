"""What one session did in other apps, step by step. It stays on this Mac.

Every step is a line of `steps.jsonl`, as `docs/plan/computer.md` describes it. The looks and the pictures beside it are
deleted after a week, the lines stay as long as the session.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Literal

from .. import platform
from ..stakes import Outside
from .looks import Look

WEEK = 7 * 24 * 3600.0
_KEPT_NAME = re.compile(r"(?:looks/\d+\.json|pictures/\d+-(?:before|after|asked)\.jpg)")


def _write(path: Path, data: bytes, *, more: bool = False) -> None:
    """Only the person may read it. On Windows a file takes that from its folder."""
    platform.create_private_dir(path.parent)
    number = os.open(path, os.O_WRONLY | os.O_CREAT | (os.O_APPEND if more else os.O_TRUNC), 0o600)
    with os.fdopen(number, "wb") as file:
        file.write(data)


def arrival(client: Any = None) -> dict[str, float]:
    """The Mac and helper share a clock. Ignore unknown fields, stale dates and non-numbers."""
    now = time.time()
    row = {"received": now}
    if isinstance(client, dict):
        for key in ("speech", "submitted", "session"):
            value = client.get(key)
            if type(value) in (float, int) and now - 3600 <= value <= now:
                row[key] = value
    return row


class Timeline:
    """Each correction has its own arrival and look. Corrections sent together share the rest."""

    def __init__(self, folder: Path) -> None:
        self._file = folder / "timing.jsonl"
        self._rows: list[dict[str, float]] = []

    def start(self, rows: list[dict[str, float]]) -> None:
        self.end()
        self._rows = rows
        self.mark("session")

    def mark(self, event: Literal["session", "ready", "prompt", "word", "tool", "end"]) -> None:
        if self._rows and (event == "session" or event not in self._rows[0]):
            now = time.time()
            for row in self._rows:
                row.setdefault(event, now)

    def looked(self, index: int) -> None:
        if index < len(self._rows):
            self._rows[index].setdefault("look", time.time())

    def step(self) -> None:
        if self._rows:
            now = time.time()
            for row in self._rows:
                row.setdefault("first", now)
                row["last"] = now

    def end(self) -> None:
        if not self._rows:
            return
        self.mark("end")
        rows, self._rows = self._rows, []
        try:
            _write(self._file, b"".join(json.dumps(row).encode() + b"\n" for row in rows), more=True)
        except OSError:
            # Timing must never prevent a stop or the next message.
            pass


class Record:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.timeline = Timeline(folder)
        self._steps = folder / "steps.jsonl"
        self._last_look: tuple[Look, str] | None = None
        self.count = sum(1 for _ in self._lines())
        numbers = [int(path.stem) for path in (folder / "looks").glob("*.json") if path.stem.isdigit()]
        self._looks = max(numbers, default=0)

    def _lines(self) -> list[str]:
        try:
            return self._steps.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

    def add(self, step: dict[str, Any]) -> dict[str, Any]:
        """Writes a step down and gives it its number."""
        if step.get("do") != "look" and step.get("status") in ("OK", "NO_CHANGE") and "maybe_done" not in step.get("notes", ()):
            self.timeline.step()
        self.count += 1
        step = {"n": self.count, **step}
        _write(self._steps, json.dumps(step, ensure_ascii=False).encode() + b"\n", more=True)
        return step

    def keep_look(self, look: Look) -> str:
        """The name of the file it is in. The same look twice in a row is one file."""
        if self._last_look is None or self._last_look[0] != look:
            self._looks += 1
            name = f"looks/{self._looks}.json"
            _write(self.folder / name, json.dumps(look, ensure_ascii=False).encode())
            self._last_look = (look, name)
        return self._last_look[1]

    def keep_picture(self, name: str, jpeg: bytes) -> None:
        _write(self.folder / name, jpeg)

    def steps(self, last: int | None = None) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for line in self._lines()[-last if last else 0 :]:
            try:
                found.append(json.loads(line))
            except ValueError:  # The Mac went off in the middle of it.
                continue
        return found

    def outside(self) -> list[Outside]:
        """Everything from outside that the session has read until now."""
        return [Outside(text["source"], text["text"], step["at"]) for step in self.steps() for text in step.get("outside", [])]

    def file(self, name: str) -> Path | None:
        """A look or a picture by the name it has in a step, if it is still there."""
        path = self.folder / name
        return path if _KEPT_NAME.fullmatch(name) and path.is_file() else None


def clean(folder: Path, *, now: float | None = None) -> None:
    """Deletes looks and pictures of all sessions that are older than a week."""
    oldest = (now or time.time()) - WEEK
    for path in (*folder.glob("*/looks/*.json"), *folder.glob("*/pictures/*.jpg")):
        try:
            if path.stat().st_mtime < oldest:
                path.unlink()
        except OSError:
            continue
