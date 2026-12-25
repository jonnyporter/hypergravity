"""Brings two lines of work together.

In the folder of an agent, main is taken in and the places stay open in which Git cannot decide, so
that the agent can. Everywhere else two commits are joined without touching a file, and nobody's
folder ever stands in the middle of a merge.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .git_run import GitProblem, ask, do, in_words, run
from .git_work import refuse_secrets

_MARK = re.compile(rb"^(?:<{7}|\|{7}|>{7}) ", re.MULTILINE)


class Clash(GitProblem):
    """Both sides changed the same lines. Nothing was done."""

    def __init__(self, files: list[str]) -> None:
        super().__init__(f"Both have changed the same lines in {', '.join(files[:3])}.")
        self.files = files


@dataclass
class Disputed:
    """A file in which Git could not decide."""

    path: str
    # Both sides stand in it, one of them deleted it, or it is not text and has one of the two.
    how: Literal["marks", "deleted_here", "deleted_there", "whole"]


# In the folder of an agent, with the root of the repository as the folder


async def is_merging(root: str) -> bool:
    return await ask(root, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") is not None


async def begin_merge(root: str, branch: str) -> list[Disputed]:
    """Takes a branch in and commits that, unless there is something to decide. Then the merge stays
    open with both sides in the files. All that was changed before has to be committed."""
    if not await is_merging(root):
        code, out, err = await run(
            ["git", "-c", "merge.conflictStyle=zdiff3", "merge", "--no-ff", "--no-commit", "--no-autostash", "--quiet", branch],
            root, limit=600,
        )  # fmt: skip
        if not await is_merging(root):
            if code != 0:
                raise GitProblem(in_words(err or out))
            return []
    disputed = await _disputed(root)
    if not disputed:
        await conclude_merge(root)
    return disputed


async def conclude_merge(root: str, only: list[str] | None = None) -> bool:
    """Commits a merge in which everything is decided. `False` as long as both sides still stand in
    a file. With `only`, no other files are added, since they belong to somebody else."""
    if not await is_merging(root):
        return True
    unmerged = [path for path, _ in await _unmerged(root)]
    if await with_marks(root, unmerged):
        return False
    new = await do(root, "ls-files", "--others", "--exclude-standard", "-z")
    paths = [path for path in new.split("\0") if path and (only is None or path in only)]
    refuse_secrets(paths)
    if only is None:
        await do(root, "add", "--all")
    elif wanted := [path for path in dict.fromkeys([*unmerged, *only]) if await _is_known(root, path)]:
        listed = "\0".join(f":(literal){path}" for path in wanted)
        await do(root, "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul", given=listed)
    # The message that Git has prepared, without its remarks.
    await do(root, "commit", "--no-edit", "--cleanup=strip", limit=600)
    return True


async def _is_known(root: str, path: str) -> bool:
    """Git refuses the name of a file that neither it nor the folder has."""
    return (Path(root) / path).exists() or bool(await ask(root, "ls-files", "--", f":(literal){path}"))


async def give_up_merge(root: str) -> None:
    if await is_merging(root):
        await do(root, "merge", "--abort")


async def with_marks(root: str, paths: list[str]) -> list[str]:
    """The files in which both sides still stand next to each other."""

    def look() -> list[str]:
        found = []
        for path in paths:
            try:
                if _MARK.search((Path(root) / path).read_bytes()):
                    found.append(path)
            except OSError:
                continue
        return found

    return await asyncio.to_thread(look) if paths else []


async def titles_of(root: str, branch: str, paths: list[str], most: int = 6) -> list[str]:
    """What the commits that this folder does not have yet say about the files."""
    told = await ask(root, "log", "--no-merges", f"--max-count={most}", "--format=%s", f"HEAD..{branch}", "--", *paths)
    return (told or "").splitlines()


async def _unmerged(root: str) -> list[tuple[str, str]]:
    told = await do(root, "status", "--porcelain=v2", "-z", "--untracked-files=no")
    entries = [entry.split(" ", 10) for entry in told.split("\0") if entry.startswith("u ")]
    return [(entry[10], entry[1]) for entry in entries]


async def _disputed(root: str) -> list[Disputed]:
    found = []
    unmerged = await _unmerged(root)
    marked = set(await with_marks(root, [path for path, _ in unmerged]))
    for path, how in unmerged:
        if path in marked:
            found.append(Disputed(path, "marks"))
        elif how in ("DU", "UD"):
            found.append(Disputed(path, "deleted_here" if how == "DU" else "deleted_there"))
        elif how != "DD" and await _is_whole(root, path):
            found.append(Disputed(path, "whole"))
    return found


async def _is_whole(root: str, path: str) -> bool:
    """Not text, so there is only one or the other. A text without marks has been decided already."""

    def look() -> bool:
        try:
            with (Path(root) / path).open("rb") as file:
                return b"\0" in file.read(8000)
        except OSError:
            return False

    return await asyncio.to_thread(look)


# Without touching a file


async def join(folder: str, ours: str, theirs: str, message: str) -> str:
    """A commit that has both, in no branch yet."""
    code, out, err = await run(
        ["git", "merge-tree", "--write-tree", "--name-only", "-z", "--no-messages", ours, theirs], folder, limit=120
    )
    tree, *files = out.split("\0")
    if code == 1:
        raise Clash(sorted({path for path in files if path}))
    if code != 0:
        raise GitProblem(in_words(err or out))
    signed = ["-S"] if await ask(folder, "config", "--type=bool", "--get", "commit.gpgSign") == "true" else []
    return await do(
        folder, "commit-tree", tree, "-p", ours, "-p", theirs, *signed, "-F", "-", given=message, limit=120
    )
