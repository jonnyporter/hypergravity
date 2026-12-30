"""Work that belongs to no project.

It gets a folder of its own in `~/Hypergravity`, named after the day and its first words, and works there like in any other.
While nothing is in it, the folder is only there during a run: a question that needs no files leaves nothing behind. Nobody's
files are ever at stake, since `rmdir` can't take a folder with anything in it, and only folders on our own list are tried."""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import sys
import unicodedata
from collections.abc import Callable
from contextlib import suppress
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from . import words
from .config import homes_without_project
from .git_run import GitProblem

if TYPE_CHECKING:
    from .db import Database
    from .models import SessionSummary

# Neither is a folder, so an older helper refuses them and doesn't quietly work in the default project.
# A question can only read and answer. It is for the quick question, and for apps that know nothing else.
QUESTION = "hypergravity://question"
WORK = "hypergravity://work"

_LONGEST_NAME, _MOST_WORDS, _MOST_TRIES, _MOST_LOOKS = 48, 7, 200, 100
# The Finder leaves this where somebody has looked.
_NOTHING = {".DS_Store"}


def name_for(said: str, day: date) -> str:
    """Something a person recognises in the Finder: the day, and the first words of what they asked for."""
    said = unicodedata.normalize("NFC", next((line for line in said.splitlines() if line.strip()), ""))
    said = re.sub(r"\S*[/\\@]\S*", " ", said)  # addresses, paths, mentions
    said = re.sub(r"['’ʼ`]", "", said)
    said = re.sub(r"[^\w-]|_", " ", said)
    picked = ""
    for word in [word for word in (one.strip("-") for one in said.split()) if word][:_MOST_WORDS]:
        longer = f"{picked} {word}".strip()
        if len(longer) > _LONGEST_NAME:
            # Some languages put no spaces between words.
            picked = picked or word[: _LONGEST_NAME // 2]
            break
        picked = longer
    return f"{day.isoformat()} {picked[:1].upper()}{picked[1:]}".strip()


def shown(folder: str) -> str:
    """As a person writes it."""
    home = os.path.realpath(Path.home())
    return "~" + folder[len(home):] if folder.startswith(home + os.sep) else folder


def is_question(database: Path, folder: str) -> bool:
    """One of the folders for questions, which only reads. See `create_session`."""
    return Path(folder).parent.name == "Questions" and Path(folder).parent.parent == database.parent.resolve()


def is_without(database: Path, session: SessionSummary) -> bool:
    return session.without_project or is_question(database, session.workspace_path)


def has_files(folder: str) -> bool:
    try:
        return not set(os.listdir(folder)) <= _NOTHING
    except OSError:
        return False


def leave_nothing(folder: str) -> bool:
    """Takes an empty folder away. Anything that is in it, whoever put it there, keeps it."""
    try:
        if os.path.islink(folder) or os.path.isjunction(folder):
            return False
        inside = set(os.listdir(folder))
        if inside and inside <= _NOTHING:
            for name in inside:
                os.unlink(os.path.join(folder, name))
        elif inside:
            return False
        os.rmdir(folder)
    except OSError:
        return False
    return True


def _is_held(folder: str) -> bool:
    """Windows keeps a folder for as long as a program is at work there, also while it is ending."""
    try:
        return sys.platform == "win32" and not os.path.isjunction(folder) and set(os.listdir(folder)) <= _NOTHING
    except OSError:
        return False


class OwnFolders:
    """The folders we made. One that a person made a project, or whose session is gone, is no longer ours."""

    def __init__(self, database: Database) -> None:
        self._db = database
        # The folder of each run, so that none loses it under its feet.
        self._runs: dict[str, str] = {}
        self._waiting: dict[str, asyncio.Task[None]] = {}
        # For example a terminal that is open there.
        self.is_open: Callable[[str], bool] = lambda folder: False

    async def start(self) -> None:
        """What an end that nobody had planned left behind."""
        for folder in await self._db.own_folders():
            if await self._db.has_session_in(folder):
                self._tidy(folder)
            else:
                await self.let_go(folder)
        await self._tidy_above()

    async def make(self, said: str) -> str:
        above = await self._home()
        # A name also stays taken while its folder is away.
        taken = await self._db.own_folders()
        name = name_for(said, date.today())
        for number in range(1, _MOST_TRIES):
            folder = str(above / (name if number == 1 else f"{name} {number}"))
            if folder in taken:
                continue
            try:
                os.makedirs(folder)
            except FileExistsError:
                continue
            except OSError as exc:
                raise GitProblem(words.NO_OWN_FOLDER) from exc
            await self._db.add_own_folder(folder)
            return folder
        raise GitProblem(words.NO_OWN_FOLDER)

    async def _home(self) -> Path:
        for folder in homes_without_project(self._db.db_path):
            if await self._made(folder) or (folder.is_dir() and not (folder / ".git").exists()):
                return Path(os.path.realpath(folder))
        raise GitProblem(words.NO_OWN_FOLDER)

    async def _made(self, home: Path) -> bool:
        try:
            home.mkdir()
        except FileExistsError:
            return False
        except OSError as exc:
            raise GitProblem(words.NO_OWN_FOLDER) from exc
        await self._db.add_own_folder(str(home), is_home=True)
        return True

    async def begin(self, folder: str, run_id: str) -> None:
        """Before a run. It is the same place again, so an agent finds its conversation."""
        self._runs[run_id] = folder
        await self.ready(folder)

    async def ready(self, folder: str) -> None:
        if os.path.isdir(folder):
            return
        await self._made(Path(folder).parent)
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            raise GitProblem(words.NO_OWN_FOLDER) from exc

    async def end(self, run_id: str) -> None:
        folder = self._runs.pop(run_id, None)
        if folder is not None:
            await self.tidy(folder)

    async def tidy(self, folder: str) -> None:
        if self._tidy(folder):
            await self._tidy_above()
        elif self._is_only_held(folder) and folder not in self._waiting:
            self._waiting[folder] = task = asyncio.create_task(self._tidy_when_free(folder))
            task.add_done_callback(lambda _: self._waiting.pop(folder, None))

    async def make_project(self, folder: str) -> None:
        """From now on it belongs to the person, also when it is empty."""
        if (waiting := self._waiting.pop(folder, None)) is not None:
            waiting.cancel()
        await self.ready(folder)
        await self._db.forget_own_folder(folder)

    async def let_go(self, folder: str) -> str | None:
        """Its session is gone. Files stay where they are, and this says where."""
        if folder not in await self._db.own_folders() or await self._db.has_session_in(folder):
            return None
        if folder in self._runs.values():
            return None  # Still at work there. The next start looks again.
        await self.tidy(folder)
        kept = folder not in self._waiting and os.path.isdir(folder)
        await self._db.forget_own_folder(folder)
        await self._tidy_above()
        return folder if kept else None

    def _tidy(self, folder: str) -> bool:
        # Nothing waits between the look and the step, so no run can begin in the middle.
        return folder not in self._runs.values() and not self.is_open(folder) and leave_nothing(folder)

    def _is_only_held(self, folder: str) -> bool:
        return folder not in self._runs.values() and not self.is_open(folder) and _is_held(folder)

    async def _tidy_when_free(self, folder: str) -> None:
        """The program of a run ends after the run. What is held for longer waits for the next start."""
        for _ in range(_MOST_LOOKS):
            await asyncio.sleep(0.1)
            if self._tidy(folder):
                with suppress(sqlite3.Error, ValueError):
                    await self._tidy_above()
                return
            if not self._is_only_held(folder):
                return

    async def _tidy_above(self) -> None:
        for home in await self._db.own_folders(homes=True):
            if leave_nothing(home):
                await self._db.forget_own_folder(home)
