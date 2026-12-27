"""Keep only numbers and a closed set of labels for a local support report."""

from __future__ import annotations

import asyncio
import logging
import platform
import sys
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Literal, get_args

from pydantic import BaseModel, TypeAdapter

from . import __version__
from .config import get_memory_telemetry, write_private_file
from .doctor import Finding
from .engine import EngineProblem

if TYPE_CHECKING:
    from .work_projects import WorkProjects


class MemoryPoint(BaseModel):
    utc: int
    used_gib: float
    total_gib: float


class Failure(BaseModel):
    utc: int
    kind: Literal["http", "storage", "runtime", "helper", "memory", "programs"]
    status: int | None = None


Tool = Literal["node", "python", "python3", "ruby", "cargo", "swift", "go", "java", "other"]


class Process(BaseModel):
    tool: Tool
    pid: int
    seconds: int
    cpu: float
    memory_bytes: int


class SupportReport(BaseModel):
    helper: list[int]
    python: list[int]
    macos: list[int]
    utc: int
    errors: list[Failure]
    programs: list[Process] | None
    checks: list[Finding] | None = None
    memory: list[MemoryPoint]


def _version(value: str) -> list[int]:
    return [int(part) for part in value.split(".") if part.isdecimal() and len(part) <= 6]


class Diagnostics(logging.Handler):
    def __init__(self, db_path: Path) -> None:
        super().__init__(logging.ERROR)
        self.history = db_path.with_suffix(".memory.json")
        self.lock_sample = asyncio.Lock()
        self.errors: deque[Failure] = deque(maxlen=40)
        self.memory: deque[MemoryPoint] = deque(maxlen=289)

    def emit(self, record: logging.LogRecord) -> None:
        # Never format messages, exception arguments, filenames or tracebacks.
        self.errors.append(Failure(utc=int(record.created), kind="helper"))

    def _sample(self) -> list[MemoryPoint]:
        schema = TypeAdapter(list[MemoryPoint])
        points = list(self.memory)
        if not points:
            try:
                if self.history.is_file() and self.history.stat().st_size <= 65536:
                    points = schema.validate_json(self.history.read_bytes())
            except (ValueError, OSError):
                pass
        values = get_memory_telemetry()
        now = int(time.time())
        points = [p for p in points if now - 86400 <= p.utc < now][-288:]
        points.append(MemoryPoint(
            utc=now, used_gib=values["memory_used_gb"], total_gib=values["memory_total_gb"],
        ))
        try:
            write_private_file(self.history, schema.dump_json(points).decode())
        except OSError:
            pass
        return points

    async def sample(self) -> None:
        async with self.lock_sample:
            if self.memory and 0 <= time.time() - self.memory[-1].utc < 290:
                return
            try:
                self.memory = deque(await asyncio.to_thread(self._sample), maxlen=289)
            except Exception:
                self.errors.append(Failure(utc=int(time.time()), kind="memory"))

    async def collect(self) -> None:
        while True:
            await self.sample()
            await asyncio.sleep(300)

    async def report(self, projects: WorkProjects) -> SupportReport:
        if not self.memory:
            await self.sample()
        try:
            programs = [
                Process(tool=p.name if p.name in get_args(Tool) else "other", pid=p.pid,
                        seconds=p.seconds, cpu=p.cpu, memory_bytes=p.memory)
                for p in await projects.running_strict()
            ]
        except (EngineProblem, TimeoutError, OSError):
            programs = None
            self.errors.append(Failure(utc=int(time.time()), kind="programs"))
        now = int(time.time())
        return SupportReport(
            utc=now, helper=_version(__version__), python=list(sys.version_info[:3]),
            macos=_version(platform.mac_ver()[0]), programs=programs,
            memory=[point for point in self.memory if now - 86400 <= point.utc <= now],
            errors=[error for error in self.errors.copy() if now - 86400 <= error.utc <= now],
        )
