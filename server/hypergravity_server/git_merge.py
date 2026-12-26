"""Brings two lines of work together.

In the folder of an agent, main is taken in and the places stay open in which Git cannot decide, so
that the agent can. Everywhere else two commits are joined without touching a file, and nobody's
folder ever stands in the middle of a merge.
"""

from __future__ import annotations

import asyncio
import os
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .git_run import GitProblem, ask, do, in_words, run
from .git_work import (
    COMMIT_HOOKS,
    MERGE_HOOKS,
    check_incoming_hooks,
    hooks_args,
    refuse_secrets,
    tip_of,
    unmerged,
    with_marks,
)
from .words import files_named

_ALL_MERGE_HOOKS = tuple(dict.fromkeys((*MERGE_HOOKS, *COMMIT_HOOKS)))
_NO_HOOKS: tuple[str, ...] = ("-c", "core.hooksPath=/dev/null")


class Clash(GitProblem):
    """Both sides changed the same lines. Nothing was done."""

    def __init__(self, files: list[str]) -> None:
        super().__init__(f"Clash in {files_named(files)}. Nothing was merged.")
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


async def begin_merge(
    root: str,
    branch: str,
    *,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> list[Disputed]:
    """Takes a branch in and commits that, unless there is something to decide. Then the merge stays
    open with both sides in the files. All that was changed before has to be committed."""
    if not await is_merging(root):
        hook_args = await hooks_args(root, _ALL_MERGE_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
        code, out, err = await run(
            ["git", *hook_args, "-c", "merge.conflictStyle=zdiff3", "merge", "--no-ff", "--no-commit", "--no-autostash",
             "--no-overwrite-ignore", "--quiet", branch],
            root, limit=600,
        )  # fmt: skip
        if not await is_merging(root):
            if code != 0:
                raise GitProblem(in_words(err or out))
            return []
    disputed = await _disputed(root)
    if not disputed:
        await conclude_merge(root, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    return disputed


async def conclude_merge(
    root: str,
    only: list[str] | None = None,
    *,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> bool:
    """Commits a merge in which everything is decided. `False` as long as both sides still stand in
    a file. With `only`, no other files are added, since they belong to somebody else."""
    if not await is_merging(root):
        return True
    undecided = [path for path, _ in await unmerged(root)]
    if await with_marks(root, undecided):
        return False
    new = await do(root, "ls-files", "--others", "--exclude-standard", "-z")
    paths = [path for path in new.split("\0") if path and (only is None or path in only)]
    refuse_secrets(paths)
    hook_args = await hooks_args(root, _ALL_MERGE_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    if only is None:
        await do(root, "add", "--all")
    elif wanted := [path for path in dict.fromkeys([*undecided, *only]) if await _is_known(root, path)]:
        listed = "\0".join(f":(literal){path}" for path in wanted)
        await do(root, "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul", given=listed)
    # The message that Git has prepared, without its remarks.
    await do(root, *hook_args, "commit", "--no-edit", "--cleanup=strip", limit=600)
    return True


async def _is_known(root: str, path: str) -> bool:
    """Git refuses the name of a file that neither it nor the folder has."""
    return (Path(root) / path).exists() or bool(await ask(root, "ls-files", "--", f":(literal){path}"))


async def give_up_merge(root: str) -> None:
    if await is_merging(root):
        await do(root, "merge", "--abort")


async def titles_of(root: str, branch: str, paths: list[str], most: int = 6) -> list[str]:
    """What the commits that this folder does not have yet say about the files."""
    told = await ask(
        root, "--literal-pathspecs", "log", "--no-merges", f"--max-count={most}", "--format=%s", f"HEAD..{branch}", "--", *paths
    )
    return (told or "").splitlines()


async def _disputed(root: str) -> list[Disputed]:
    found = []
    undecided = await unmerged(root)
    marked = set(await with_marks(root, [path for path, _ in undecided]))
    for path, how in undecided:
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
    if alike := await _alike(folder, ours, tree):
        raise SameName(alike)
    signed = ["-S"] if await ask(folder, "config", "--type=bool", "--get", "commit.gpgSign") == "true" else []
    return await do(
        folder, "commit-tree", tree, "-p", ours, "-p", theirs, *signed, "-F", "-", given=message, limit=120
    )


async def _alike(folder: str, ours: str, tree: str) -> list[str]:
    """New files whose names a Mac cannot tell from those of others. One would be written over the other."""
    if await ask(folder, "config", "--type=bool", "--get", "core.ignoreCase") != "true":
        return []
    new = await do(folder, "diff-tree", "-r", "--name-only", "--no-renames", "--diff-filter=A", "-z", ours, tree)
    if not new:
        return []
    names: defaultdict[str, list[str]] = defaultdict(list)
    for path in (await do(folder, "ls-tree", "-r", "--name-only", "-z", tree)).split("\0"):
        names[_plain(path)].append(path)
    alike = {_plain(path) for path in new.split("\0") if path}
    return sorted(path for name in alike if len(names[name]) > 1 for path in names[name])


def _plain(path: str) -> str:
    return unicodedata.normalize("NFD", path).casefold()


class SameName(GitProblem):
    """Both sides have a file of this name, but for capital letters. Nothing was done."""

    def __init__(self, files: list[str]) -> None:
        super().__init__(
            f"{files[0]} and {files[1]} differ only in case and can’t share a folder on macOS, so nothing was merged. "
            "Rename one so neither is lost."
        )
        self.files = files


class Moved(GitProblem):
    """The branch is not where it was any more. Nothing was done."""


class InTheWay(GitProblem):
    """Files that would be written over, because someone has not committed them. Nothing was done."""

    def __init__(self, files: list[str]) -> None:
        super().__init__(f"Uncommitted changes in {files_named(files)} would be overwritten. Nothing was merged.")
        self.files = files


class Busy(GitProblem):
    """Someone is in the middle of a merge or the like in that folder. Nothing was done."""


async def _is_busy(folder: str) -> bool:
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if await ask(folder, "rev-parse", "--verify", "--quiet", name) is not None:
            return True
    # What a stash or a squash could not join is open as well, and none of these names tells it.
    return await _is_rebasing(folder) or bool(await unmerged(folder))


async def take_in(
    root: str,
    branch: str,
    *,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> None:
    """The same as a merge of that branch, when there is nothing to decide."""
    own = await ask(root, "symbolic-ref", "--short", "HEAD") or "HEAD"
    ours, theirs = await tip_of(root, "HEAD"), await tip_of(root, f"refs/heads/{branch}")
    if not ours or not theirs:
        raise Moved
    both = await join(root, ours, theirs, f"Merge branch '{branch}' into {own}")
    if await tip_of(root, "HEAD") != ours:
        raise Moved
    if await _is_busy(root):
        raise Busy
    hook_args = await hooks_args(root, MERGE_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    if not hook_args:
        await check_incoming_hooks(root, both, MERGE_HOOKS, approved_hooks=approved_hooks)
    await _move_to(root, both, hook_args=hook_args)


async def put_into(
    root: str,
    branch: str,
    tip: str,
    checked: str | None = None,
    *,
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> str:
    """Merges the branch the folder is on into another one, which has to be at `tip` still. The
    folder that has that one checked out gets the new files. If there is none, only the branch moves.
    Returns the full 40-char SHA of the merge commit."""
    own = await ask(root, "symbolic-ref", "--short", "HEAD")
    if own is None:
        raise GitProblem("This folder isn’t on a branch. Nothing was merged. Create a branch first.")
    into = "" if branch in ("main", "master") else f" into {branch}"
    source = checked or await tip_of(root, "HEAD")
    target = f"refs/heads/{branch}"
    if not source or await tip_of(root, target) != tip:
        raise Moved
    both = await join(root, tip, source, f"Merge branch '{own}'{into}")
    place = await _folder_on(root, branch)
    if place is None:
        note = f"merge {own}: Hypergravity"
        if await ask(root, *_NO_HOOKS, "update-ref", "-m", note, target, both, tip) is None:
            raise Moved
        return both
    if await _is_busy(place):
        raise Busy
    if await ask(place, "symbolic-ref", "HEAD") != target or await tip_of(place, "HEAD") != tip:
        raise Moved
    hook_args = await hooks_args(place, MERGE_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    if not hook_args:
        await check_incoming_hooks(place, both, MERGE_HOOKS, approved_hooks=approved_hooks)
    try:
        await _move_to(place, both, hook_args=hook_args)
    except GitProblem:
        if await tip_of(root, target) != tip:
            raise Moved from None
        raise
    return both


async def _move_to(
    folder: str, commit: str, *, hook_args: Sequence[str] = _NO_HOOKS,
    expected_tip: str | None = None, expected_ref: str | None = None,
) -> None:
    """To a commit that has all there is, with its files. Once begun, it goes to its end."""
    before = await tip_of(folder, "HEAD")
    root = Path(await do(folder, "rev-parse", "--show-toplevel"))
    paths = [path for path in (await do(root, "diff", "--name-only", "--no-renames", "-z", "HEAD", commit)).split("\0") if path]
    states = await asyncio.to_thread(lambda: {path: _state(root / path) for path in paths})
    if expected_tip is not None and (
        before != expected_tip or await ask(folder, "symbolic-ref", "-q", "HEAD") != expected_ref
        or await tip_of(folder, "HEAD") != expected_tip
    ):
        raise Moved
    command = ["git", *hook_args, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", "--quiet", commit]
    # What Git says is read below, so it has to be English.
    moving = asyncio.ensure_future(run(command, folder, limit=600, env={"LANGUAGE": "en"}))
    try:
        code, out, err = await asyncio.shield(moving)
    except asyncio.CancelledError:
        await asyncio.wait([moving], timeout=20)
        raise
    if code == 0 or (now := await tip_of(folder, "HEAD")) == commit:
        return
    files = await _open_among(folder, commit)
    if files and "Aborting" in err:
        raise InTheWay(files)
    if now == before:
        await _undo(str(root), commit, [path for path in files if _state(root / path) != states.get(path)])
    raise GitProblem(in_words(err or out))


def _state(place: Path) -> tuple[int, int, int] | None:
    """Is another one after somebody has written the file."""
    try:
        found = place.lstat()
    except OSError:
        return None
    return found.st_ino, found.st_mtime_ns, found.st_size


async def _undo(root: str, commit: str, paths: list[str]) -> None:
    """Git looks at everything before it begins, but on a full disk or in a folder that nobody may
    write to, it ends in the middle. What it has written by then goes away again, and what it took away
    comes back. `paths` are only the files that became other ones meanwhile, since everything else belongs
    to somebody. A file that has something else in it by now is left alone, too."""
    told = await do(root, "ls-tree", "-r", "-z", commit)
    rows = [row.split("\t", 1) for row in told.split("\0") if row]
    new = {path: (about.split()[0], about.split()[2]) for about, path in rows}
    old = set((await do(root, "ls-files", "-z")).split("\0"))
    for path in paths:
        place = Path(root) / path
        if path in new and os.path.lexists(place) and await _is_from(place, root, *new[path]):
            try:
                place.unlink()
                for above in place.relative_to(root).parents[:-1]:
                    (Path(root) / above).rmdir()
            except OSError:
                pass  # There are other files in it, or it cannot be written to.
    if missing := [path for path in paths if path in old and not os.path.lexists(Path(root) / path)]:
        await do(root, "checkout-index", "--force", "-z", "--stdin", given="\0".join(missing), limit=600)


async def _is_from(place: Path, root: str, mode: str, id: str) -> bool:
    """Whether a file has what the commit has there, or the beginning of it."""
    if place.is_symlink() or mode == "120000":
        return place.is_symlink() and os.readlink(place) == await do(root, "cat-file", "blob", id)
    if not place.is_file():
        return False
    if await ask(root, "hash-object", "--", str(place)) == id:
        return True
    size = await asyncio.to_thread(lambda: place.stat().st_size)
    if size >= int(await do(root, "cat-file", "-s", id)):
        return False
    _, whole, _ = await run(["git", "cat-file", "blob", id], root)
    return whole.startswith(await asyncio.to_thread(lambda: place.read_bytes().decode(errors="ignore")))


async def _open_among(folder: str, commit: str) -> list[str]:
    """Files that are open here and different in that commit."""
    _, status, _ = await run(
        ["git", "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", "--ignored"], folder
    )
    root = await do(folder, "rev-parse", "--show-toplevel")
    different = await do(root, "diff", "--name-only", "--no-renames", "-z", "HEAD", commit)
    return sorted({entry[3:] for entry in status.split("\0") if entry[3:]} & set(different.split("\0")))


async def _folder_on(folder: str, branch: str) -> str | None:
    """The one that has the branch checked out, also in the middle of a rebase of it."""
    listed = await do(folder, "worktree", "list", "--porcelain", "-z")
    for entry in listed.split("\0\0"):
        lines = entry.strip("\0").split("\0")
        place = lines[0].removeprefix("worktree ")
        if not Path(place).is_dir():
            continue  # It was deleted, and Git has not noticed.
        if f"branch refs/heads/{branch}" in lines or ("detached" in lines and await _is_rebasing(place, branch)):
            return place
    return None


async def _is_rebasing(folder: str, branch: str | None = None) -> bool:
    for name in ("rebase-merge", "rebase-apply"):
        place = await ask(folder, "rev-parse", "--path-format=absolute", "--git-path", name)
        if place and Path(place).is_dir():
            told = Path(place, "head-name")
            return branch is None or (told.is_file() and told.read_text().strip() == f"refs/heads/{branch}")
    return False
