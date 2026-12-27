"""Local checks. Only fixed codes may travel with the private report."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, StrictBool
from starlette.datastructures import State

from . import config, disk_space, words
from .engine import EngineProblem
from .lifecycle import CommandRegistry
from .localmodels.service import LocalModels

Part = Literal["helper", "database", "git", "agents", "phone", "relay", "models", "disk", "copies", "processes"]
Result = Literal["fine", "unavailable", "sign_in", "low", "left", "checking", "off", "unused"]


class Finding(BaseModel):
    part: Part
    result: Result


class Line(Finding):
    text: str
    action: Literal["kept", "processes"] | None = None
    folder: str | None = None


class Repair(BaseModel):
    action: Literal["safe", "processes"]
    confirm: StrictBool = False


def database(path: Path, *, refresh: bool = False) -> Result:
    # Never create an empty database in place of a missing one.
    deadline = time.monotonic() + 5
    try:
        uri = path.absolute().as_uri()
        if refresh:
            with closing(sqlite3.connect(uri + "?mode=rw", uri=True, timeout=0)) as writer:
                writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        with closing(sqlite3.connect(uri + "?mode=ro", uri=True, timeout=1)) as conn:
            conn.execute("SELECT id FROM messages LIMIT 1").fetchone()
            conn.execute("SELECT id FROM sessions LIMIT 1").fetchone()
            conn.set_progress_handler(lambda: time.monotonic() > deadline, 10000)
            if conn.execute("PRAGMA quick_check(1)").fetchone() == ("ok",):
                return "fine"
    except sqlite3.Error:
        if time.monotonic() > deadline:
            return "checking"
    return "unavailable"


def unclaimed(folder: Path, workspaces: set[str]) -> bool:
    if not folder.is_dir() or folder.is_symlink():
        return False
    known = {Path(path).resolve() for path in workspaces}
    for copy in folder.iterdir():
        if copy.is_symlink() or not (copy / ".git").is_file():
            continue
        if time.time() - copy.stat().st_mtime < 86400:
            continue
        root = copy.resolve()
        if not any(path.is_relative_to(root) for path in known):
            return True
    return False


async def inspect(state: State, *, refresh: bool = False) -> list[Line]:
    result: list[Line] = []

    def add(part: Part, status: Result, message: str) -> None:
        result.append(Line(part=part, result=status, text=message))

    add("helper", "fine", words.DOCTOR_HELPER)
    db = state.db
    health = await asyncio.to_thread(database, db.db_path, refresh=refresh)
    if health == "fine":
        add("database", health, words.DOCTOR_DATABASE)
    elif health == "checking":
        add("database", health, words.DOCTOR_WAIT)
    else:
        add("database", health, words.DOCTOR_DATABASE_BAD)
    try:
        await state.work._engine.ask("running", paths=[], limit=4)
        add("git", "fine", words.DOCTOR_GIT)
    except (OSError, TimeoutError, EngineProblem):
        add("git", "unavailable", words.DOCTOR_GIT_BAD)

    try:
        catalog = state.agent.agents
        async with asyncio.timeout(10):
            if refresh:
                await catalog.look(again=True)
            infos = await catalog.settled()
        for info in infos:
            if info.kind == "builtin" and info.state == "missing":
                continue
            if info.state == "ready":
                add("agents", "fine", words.doctor_ready(info.name))
            elif info.state == "signed_out":
                add("agents", "sign_in", words.doctor_sign(info.name))
            else:
                add("agents", "unavailable", words.doctor_agent_bad(info.name))
        if not any(row.part == "agents" for row in result):
            add("agents", "unused", words.DOCTOR_NONE)
    except (TimeoutError, OSError):
        add("agents", "checking", words.DOCTOR_AGENTS_WAIT)

    relay = state.relay
    if refresh and relay.enabled and not relay.connected:
        try:
            await relay.reconnect(timeout=4)
        except (TimeoutError, OSError):
            pass
    phones = [row for row in state.devices.summary() if row.get("kind") == "phone"]
    if not phones:
        add("phone", "unused", words.DOCTOR_PHONE_UNUSED)
    else:
        if refresh:
            config.clear_network_cache()
        lan, tunnel = await config.async_get_network_urls(state.config.port)
        if any(row.get("connected") for row in phones) or relay.connected or tunnel or not lan.startswith("http://127."):
            add("phone", "fine", words.DOCTOR_PHONE)
        else:
            add("phone", "unavailable", words.DOCTOR_PHONE_BAD)
    if not relay.enabled:
        add("relay", "off", words.DOCTOR_OFF)
    elif relay.connected:
        add("relay", "fine", words.DOCTOR_RELAY)
    else:
        add("relay", "unavailable", words.DOCTOR_RELAY_BAD)

    models = state.lmstudio
    if isinstance(models, LocalModels):
        library = models.library
        try:
            if refresh or library.looked_at is None:
                await asyncio.wait_for(models.look(), timeout=8)
            entries = await asyncio.to_thread(library.entries)
            selected = library.get(state.config.default_model)
            if not entries:
                add("models", "unused", words.DOCTOR_NO_MODELS)
            elif any(e.why in {"drive_missing", "drive_silent", "no_access"} for e in entries):
                add("models", "unavailable", words.DOCTOR_DRIVE)
            elif (selected and selected.why) or all(entry.why for entry in entries):
                add("models", "unavailable", words.DOCTOR_MODELS_BAD)
            else:
                add("models", "fine", words.DOCTOR_MODELS)
        except (TimeoutError, OSError):
            add("models", "unavailable", words.DOCTOR_DRIVE)
    else:
        add("models", "unused", words.DOCTOR_EXTERNAL)

    free = disk_space.free_bytes(db.db_path)
    if free is None:
        add("disk", "unavailable", words.DOCTOR_NO_DISK)
    elif free < disk_space.MIN_FREE:
        add("disk", "low", words.DOCTOR_DISK_BAD)
        if isinstance(models, LocalModels) and await asyncio.to_thread(models.kept.size):
            result[-1].action = "kept"
    else:
        add("disk", "fine", words.DOCTOR_DISK)

    try:
        sessions = await db.list_sessions(include_deleted=True)
        paths = {s.workspace_path for s in sessions}
        paths.update(r.folder for r in state.work.records.values() if r.folder)
        folder = db.db_path.parent / "worktrees"
        if await asyncio.to_thread(unclaimed, folder, paths):
            add("copies", "left", words.DOCTOR_COPIES_BAD)
            result[-1].folder = str(folder)
        else:
            add("copies", "fine", words.DOCTOR_COPIES)
    except (sqlite3.Error, OSError):
        add("copies", "unavailable", words.DOCTOR_COPIES_WAIT)

    if await asyncio.to_thread(CommandRegistry.shared().leftovers):
        add("processes", "left", words.DOCTOR_LEFT)
        result[-1].action = "processes"
    else:
        add("processes", "fine", words.DOCTOR_PROCESSES)
    return result


async def stop(approved: dict[int, str]) -> None:
    await asyncio.to_thread(CommandRegistry.shared().stop_leftovers, approved)
