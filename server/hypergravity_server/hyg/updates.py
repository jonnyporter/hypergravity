"""A foreground terminal can ask the app to show an update. Only the app can install it."""

from __future__ import annotations

import asyncio
import json
import os
import re
import stat
import sys
import uuid

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
from pathlib import Path
from typing import Any

from .. import __version__
from ..update_activity import packaged_build
from . import words
from .confirm import NotConfirmed, Review
from .screen import Keyboard, Screen

_LIMIT = 131072


def _folder() -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    folder = os.open(Path.home() / ".hypergravity/updates", flags | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW))
    info = os.fstat(folder)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(folder)
        raise PermissionError
    return folder


def _read(directory: int, name: str) -> int:
    file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
    info = os.fstat(file)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077
            or info.st_uid != os.getuid() or info.st_size > _LIMIT):
        os.close(file)
        raise PermissionError
    return file


def _version(data: Any) -> str:
    if not isinstance(data, dict):
        raise ValueError
    for key in ("version", "build"):
        value = data.get(key)
        if not isinstance(value, str) or len(value) > 40 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,2}", value):
            raise ValueError
    return f"{data['version']} ({data['build']})"


def _report(directory: int) -> tuple[str, dict[str, Any] | None]:
    with os.fdopen(_read(directory, "instance"), "rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise ValueError
    with os.fdopen(_read(directory, "terminal"), "rb") as file:
        report = json.loads(file.read(_LIMIT))
    if not isinstance(report, dict):
        raise ValueError
    current = _version(report.get("running"))
    offer = report.get("ready")
    if offer is not None:
        _version(offer)
    return current, offer


def version() -> str:
    line = words.hyg_version(__version__)
    try:
        directory = _folder()
        try:
            current, offer = _report(directory)
        finally:
            os.close(directory)
        line += "\n" + words.app_version(current)
        if offer:
            line += "\n" + words.update_ready(_version(offer))
    except (OSError, ValueError):
        if build := packaged_build():
            line += "\n" + words.app_version(words.plain(build, strict=True))
    return line


async def _request(directory: int, keyboard: Keyboard, screen: Screen) -> None:
    current, offer = _report(directory)
    if offer:
        title = words.update_title(current, _version(offer))
        size = offer.get("size")
        if not isinstance(size, int) or not 0 < size <= 2**40:
            raise ValueError
        facts = [words.update_size(f"{size / 1_000_000:.1f}")]
        notes = offer.get("notes")
        if isinstance(notes, dict) and isinstance(notes.get("en"), list):
            facts += [line[:200] for line in notes["en"][:12] if isinstance(line, str)]
        build = offer["build"]
    else:
        title = words.update_check(current)
        facts = []
        build = "check"
    await Review(screen, keyboard).ask({
        "required": True, "title": title, "facts": facts,
        "action": words.UPDATE_REVIEW,
        "undo": words.UPDATE_UNDO,
    }, changed=False, local=True)
    name = str(uuid.uuid4())
    try:
        file = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        with os.fdopen(file, "wb") as stream:
            stream.write(json.dumps({"pid": os.getpid(), "build": build}).encode())
        os.replace(name, "review", src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass
    for _ in range(100):
        await asyncio.sleep(0.1)
        try:
            os.stat("review", dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            screen.say(words.UPDATE_CONTINUE)
            return
    raise TimeoutError


async def ask(screen: Screen) -> int:
    keyboard = Keyboard.find() if screen.err.isatty() and sys.stdin.isatty() else None
    if not keyboard:
        screen.say(words.SURE_TERMINAL)
        return 3
    try:
        directory = _folder()
        try:
            await _request(directory, keyboard, screen)
        finally:
            os.close(directory)
        return 0
    except NotConfirmed as exc:
        screen.say(str(exc))
        return exc.status
    except (OSError, ValueError):
        screen.say(words.UPDATE_OPEN)
        return 1
    finally:
        keyboard.close()
