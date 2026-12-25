"""What Git says about the folder of a file. Read from its own files where that is enough, because every save asks."""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..git_run import ask

_MOST_OF_LOG = 64 * 1024


@dataclass(frozen=True)
class Branch:
    """Two are equal when they are the same branch. The first message of a session gives the one of its copy
    another name, and that is no reason to hold back what somebody types."""

    # Empty when Git is on none.
    name: str = field(compare=False)
    first: str


async def git_dir_of(folder: str) -> str | None:
    """Of the next folder that is there, because an agent can have taken this one away."""
    while not os.path.isdir(folder) and folder != os.path.dirname(folder):
        folder = os.path.dirname(folder)
    return await ask(folder, "rev-parse", "--absolute-git-dir")


def branch_of(git_dir: str) -> Branch:
    """While its commits are put on top of others it still counts as the branch that it was, although Git is on
    none then."""
    for name in ("rebase-merge/head-name", "rebase-apply/head-name", "HEAD"):
        try:
            said = Path(git_dir, name).read_text().strip()
        except (OSError, UnicodeError):
            continue
        if "refs/heads/" in said:
            branch = said.split("refs/heads/", 1)[1]
            return Branch(branch, _first_name(git_dir, branch))
    return Branch("", "")


def _first_name(git_dir: str, name: str) -> str:
    try:
        with open(os.path.join(git_dir, "logs", "HEAD"), "rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - _MOST_OF_LOG))
            said = log.read().decode("utf-8", "replace")
    except OSError:
        return name
    renamed = re.findall(r"\tBranch: renamed refs/heads/(\S+) to refs/heads/(\S+)$", said, re.MULTILINE)
    for before, after in reversed(renamed):
        # Somebody can have made a new one with the old name.
        if after == name and before != name and not _is_there(git_dir, before):
            name = before
    return name


def _is_there(git_dir: str, branch: str) -> bool:
    try:
        shared = Path(git_dir, Path(git_dir, "commondir").read_text().strip())
    except OSError:
        shared = Path(git_dir)
    if (shared / "refs" / "heads" / branch).exists():
        return True
    try:
        return f" refs/heads/{branch}\n" in (shared / "packed-refs").read_text()
    except (OSError, UnicodeError):
        return False


async def until_git_is_done(git_dir: str) -> None:
    """On the way to another branch Git changes the files first, and says at the end where it is."""
    lock = Path(git_dir, "index.lock")
    for _ in range(40):
        try:
            if time.time() - lock.stat().st_mtime > 10:
                # Left behind by a crash.
                return
        except OSError:
            return
        await asyncio.sleep(0.05)


async def known_to_git(folder: str, name: str, git_dir: str | None) -> tuple[bool, bool]:
    """Whether a file is in Git, and whether Git leaves it out."""
    if git_dir is None:
        return False, False
    listed, ignored = await asyncio.gather(
        ask(folder, "--literal-pathspecs", "ls-files", "-z", "--", name),
        ask(folder, "check-ignore", "-q", "--", name),
    )
    return bool(listed), ignored is not None
