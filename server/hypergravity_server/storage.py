"""Space on this Mac. The project owns its Git objects, including checkpoint trees."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from fastapi import HTTPException
from pydantic import BaseModel, StrictBool

from . import disk_space, git_run, packing
from .copy_setup import SpaceReport, scan_space
from .localmodels.service import LocalModels

if TYPE_CHECKING:
    from .db import Database
    from .lmstudio import LMStudioClient
    from .work_projects import WorkProjects


class ProjectSize(BaseModel):
    path: str
    copies: SpaceReport
    checkpoints: int | None


class Storage(BaseModel):
    conversations: int
    kept: int
    projects: list[ProjectSize]


class MakeRoom(BaseModel):
    kind: Literal["conversations", "checkpoints", "kept"]
    path: str | None = None
    confirm: StrictBool = False


async def checkpoints(path: str) -> int | None:
    # Count shared objects only once. Exclude objects also held by normal Git history.
    try:
        size = await git_run.ask(
            path, "rev-list", "--objects", "--disk-usage", "--glob=refs/deckel/checkpoints/*",
            "--glob=refs/oovra/cp/*", "--not", "--branches", "--tags", "--remotes",
            env={"GIT_NO_LAZY_FETCH": "1"},
        )
        return int(size) if size and size.isdecimal() else None
    except (OSError, git_run.GitProblem):
        return None


def file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


async def measure(db: Database, projects: WorkProjects, models: LMStudioClient) -> Storage:
    rows = []
    for project in await projects.listed():
        path = project.path
        if not await asyncio.to_thread(Path(path).is_dir):
            continue
        copies = await scan_space(path)
        size = await checkpoints(path)
        if copies.copy_count or size:
            rows.append(ProjectSize(path=path, copies=copies, checkpoints=size))
    return Storage(
        conversations=file_size(db.db_path) + file_size(Path(f"{db.db_path}-wal")),
        kept=await asyncio.to_thread(models.kept.size) if isinstance(models, LocalModels) else 0,
        projects=rows,
    )


def compact_legacy(db: Database) -> None:
    # Only on explicit request. A foreground writer takes priority over converting the file.
    path = db.db_path
    with closing(sqlite3.connect(path, timeout=0)) as conn:
        if conn.execute("PRAGMA auto_vacuum").fetchone()[0] or not conn.execute("PRAGMA freelist_count").fetchone()[0]:
            return
        if (disk_space.free_bytes(path) or 0) < 2 * path.stat().st_size + disk_space.MIN_FREE:
            return
        conn.set_progress_handler(db._write_lock.locked, 1000)
        conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        conn.execute("VACUUM")


async def make_room(body: MakeRoom, db: Database, projects: WorkProjects, models: LMStudioClient) -> None:
    if body.kind == "conversations":
        cursor = 0
        while (cursor := await asyncio.to_thread(packing.batch, db.db_path, cursor)) is not None:
            await asyncio.sleep(0.02)
        await asyncio.to_thread(compact_legacy, db)
        return
    if not body.confirm:
        raise HTTPException(409, "Confirm this change first.")  # words: draft
    if body.kind == "kept":
        if isinstance(models, LocalModels):
            await models.clear_kept()
        return
    path = body.path
    if not path or path not in {row.path for row in await projects.listed()} or not await checkpoints(path):
        raise HTTPException(409, "Checkpoints have changed. Check the project again.")  # words: draft
    await git_run.do(
        path, "-c", "core.hooksPath=/dev/null", "repack", "-d", "-l", "-n", "--threads=2",
        limit=90, env={"GIT_NO_LAZY_FETCH": "1"},
    )
