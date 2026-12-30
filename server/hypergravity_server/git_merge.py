"""Brings two lines of work together.

In the folder of an agent, main is taken in and the places stay open in which Git cannot decide, so
that the agent can. Everywhere else two commits are joined without touching a file, and nobody's
folder ever stands in the middle of a merge.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import os
import unicodedata
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from . import git_solve, platform
from .models import SolvedPlace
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
from .platform.names import here
from .words import files_named

_ALL_MERGE_HOOKS = tuple(dict.fromkeys((*MERGE_HOOKS, *COMMIT_HOOKS)))
_NO_HOOKS: tuple[str, ...] = ("-c", "core.hooksPath=/dev/null")


class Clash(GitProblem):
    """Both sides changed the same lines. Nothing was done."""

    def __init__(self, files: list[str], tree: str = "") -> None:
        self.tree = tree
        super().__init__(f"Clash in {files_named(files)}. Nothing was merged.")
        self.files = files


@dataclass
class Disputed:
    """A file in which Git could not decide."""

    path: str
    # Both sides stand in it, one of them deleted it, or Git needs a choice about the file itself.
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
    code = None
    out = err = ""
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
    if code != 0:
        # Some directory conflicts leave no higher stages in the index.
        _, paths = await _merge_tree(root, "HEAD", "MERGE_HEAD", messages_only=bool(disputed))
        known = {item.path for item in disputed}
        disputed.extend(Disputed(path, "whole") for path in paths if path not in known)
        if code and not disputed:
            raise GitProblem(in_words(err or out))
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
        else:
            # Renames, links and mode conflicts can leave ordinary text without marks.
            found.append(Disputed(path, "whole"))
    return found


# Without touching a file


async def join(folder: str, ours: str, theirs: str, message: str) -> str:
    """A commit that has both, in no branch yet."""
    tree, files = await _merge_tree(folder, ours, theirs)
    if files:
        raise Clash(files, tree)
    return await _commit(folder, tree, ours, theirs, message)


async def _merge_tree(folder: str, ours: str, theirs: str, *, messages_only: bool = False) -> tuple[str, list[str]]:
    code, out, err = await run(
        ["git", "merge-tree", "--write-tree", "--name-only", "-z", "--messages", ours, theirs], folder, limit=120
    )
    tree, _, rest = out.partition("\0")
    if code == 0:
        return tree, []
    if code != 1:
        raise GitProblem(in_words(err or out))
    # After the unmerged names Git lists messages as path count, paths, type and text.
    fields = iter(rest.split("\0"))
    indexed = set(iter(lambda: next(fields, ""), ""))
    files = set() if messages_only else indexed.copy()
    while count := next(fields, ""):
        paths = [next(fields) for _ in range(int(count))]
        kind = next(fields)
        next(fields)
        # Use the actual index for staged conflicts. Temporary names in
        # merge-tree can differ from the working tree's names.
        if kind.startswith("CONFLICT") and (not messages_only or indexed.isdisjoint(paths)):
            files.update(paths)
    if not files and not indexed:
        raise GitProblem(in_words(err or out))
    return tree, sorted(files)


async def _commit(folder: str, tree: str, ours: str, theirs: str, message: str) -> str:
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
            here(f"{files[0]} and {files[1]} differ only in case and can’t share a folder on macOS, so nothing was merged. "
            "Rename one so neither is lost.")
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


async def _version(root: str, side: str | Path, path: str) -> tuple[str, str] | None:
    if isinstance(side, Path):
        def read() -> tuple[str, str] | None:
            file = side / path
            if file.resolve() != side.resolve() / path or not file.is_file():
                return None
            with file.open("rb") as stream:
                data = stream.read(git_solve.LIMIT + 1)
                mode = os.fstat(stream.fileno()).st_mode
            return ("100755" if mode & 0o100 else "100644", data.decode()) if len(data) <= git_solve.LIMIT else None

        found = await asyncio.to_thread(read)
        if platform.IS_WINDOWS and found and (kept := await _version(str(side), "HEAD", path)):
            # The disk does not know what can be started, and Git may write other line ends there than it keeps.
            found = kept[0], found[1] if "\r\n" in kept[1] else found[1].replace("\r\n", "\n")
        return found
    row = await do(root, "--literal-pathspecs", "ls-tree", "-lz", "--full-tree", side, "--", path)
    if not row:
        return None
    mode, kind, oid, size = row.partition("\t")[0].split()
    if kind != "blob" or mode not in ("100644", "100755") or int(size) > git_solve.LIMIT:
        return None
    code, data, _ = await run(["git", "cat-file", "blob", oid], root)
    return None if code or "\ufffd" in data else (mode, data)


async def solves(
    root: str, ours: Path | str, theirs: Path | str, paths: Collection[str]
) -> dict[str, tuple[str, git_solve.Solution]]:
    """Only a single common ancestor, regular files and the default merge driver."""
    found: dict[str, tuple[str, git_solve.Solution]] = {}
    if not paths or len(paths) > 40:
        return found
    for path in paths:
        if (not git_solve.knows(path) or not path.isprintable() or "\ufffd" in path
                or any(part.casefold() in ("", ".", "..", ".git") for part in path.split("/"))):
            continue
        try:
            async with asyncio.timeout(5 if platform.IS_WINDOWS else 0.5):  # Windows takes far longer to start a program.
                tips = [await do(s, "rev-parse", "HEAD") if isinstance(s, Path) else s for s in (ours, theirs)]
                bases = (await do(root, "merge-base", "--all", *tips)).split()
                if len(bases) != 1:
                    continue
                attrs = await asyncio.gather(*(
                    do(root, "check-attr", *source, "-z", "merge", "filter", "--", path)
                    for source in ([], *([f"--source={tip}"] for tip in tips))
                ), return_exceptions=True)
                if any(not isinstance(row, str) or row.split("\0")[2::3] != ["unspecified", "unspecified"] for row in attrs):
                    continue
                versions = await asyncio.gather(
                    *(_version(root, s, path) for s in (bases[0], ours, theirs)), return_exceptions=True
                )
                known = [v for v in versions if isinstance(v, tuple)]
                if len(known) != 3 or len({v[0] for v in known}) != 1:
                    continue
                code, data, _ = await run(
                    [sys.executable, "-IS", git_solve.__file__], root,
                    given=json.dumps([path, *(v[1] for v in known)]),
                )
                if not code and (result := json.loads(data)):
                    found[path] = known[0][0], git_solve.Solution(**result)
        except (GitProblem, OSError, ValueError, TimeoutError, RuntimeError):
            continue
    return found


async def _with_solved(root: str, tree: str, files: dict[str, tuple[str, git_solve.Solution]]) -> str:
    with tempfile.TemporaryDirectory() as place:
        env = {"GIT_INDEX_FILE": str(Path(place) / "index")}
        await do(root, "read-tree", tree, env=env)
        rows = []
        for path, (mode, solution) in files.items():
            oid = await do(root, "hash-object", "-w", "--stdin", given=solution.text)
            rows.append(f"{mode} {oid}\t{path}\0")
        await do(root, "update-index", "-z", "--index-info", given="".join(rows), env=env)
        return await do(root, "write-tree", env=env)


async def take_back(root: str, merge: str, ref: str) -> bool:
    """Never move a different branch or discard edits, even if a check wrote them."""
    if await _is_busy(root) or await ask(root, "status", "--porcelain", "-z") != "":
        return False
    if await ask(root, "for-each-ref", "--format=%(refname)", "--contains", merge, "refs/heads", "refs/remotes") != ref:
        return False
    # An editor can restore the same bytes with a different timestamp. With optional
    # locks off, status leaves the old timestamp and reset --keep refuses the file.
    if await ask(root, *_NO_HOOKS, "update-index", "--refresh") is None:
        return False
    removed = await do(root, "diff", "--no-renames", "--diff-filter=D", "--name-only", "-z", merge + "^1", merge)
    if any(os.path.lexists(Path(root) / path) for path in removed.split("\0") if path):
        return False
    if await ask(root, "symbolic-ref", "-q", "HEAD") != ref or await tip_of(root, "HEAD") != merge:
        return False
    return await ask(root, *_NO_HOOKS, "reset", "--keep", "--quiet", merge + "^1") is not None


async def take_in(
    root: str,
    branch: str,
    *,
    incoming: str | None = None,
    expected: str | None = None,
    remember: Callable[[list[SolvedPlace]], Awaitable[None]] | None = None,
    blocked: Collection[str] = (),
    approved_hooks: Mapping[str, str] | None = None,
    skip_hooks: bool = False,
) -> None:
    """The same as a merge of that branch, when there is nothing to decide."""
    own = await ask(root, "symbolic-ref", "--short", "HEAD") or "HEAD"
    ours, theirs = await tip_of(root, "HEAD"), incoming or await tip_of(root, f"refs/heads/{branch}")
    if expected and (expected != ours or own == branch or own == "HEAD"):
        raise Moved
    if not ours or not theirs:
        raise Moved
    ref = await ask(root, "symbolic-ref", "-q", "HEAD")
    message = f"Merge branch '{branch}' into {own}"
    places: list[SolvedPlace] = []
    try:
        if incoming and (await run(["git", "merge-base", "--is-ancestor", ours, theirs], root))[0] == 0:
            both = theirs
        else:
            both = await join(root, ours, theirs, message)
    except Clash as clash:
        if not remember or not ref or not clash.tree or not clash.files or set(blocked).intersection(clash.files):
            raise
        if await ask(root, "status", "--porcelain", "-z") != "":
            raise
        files = await solves(root, ours, theirs, clash.files)
        if set(files) != set(clash.files):
            raise
        tree = await _with_solved(root, clash.tree, files)
        both = await _commit(root, tree, ours, theirs, message)
        places = [
            SolvedPlace(path=path, first_line=s.first, ours=s.ours, theirs=s.theirs, commit=both, before=ours, ref=ref)
            for path, (_, s) in files.items()
        ]
    if await tip_of(root, "HEAD") != ours:
        raise Moved
    if await _is_busy(root):
        raise Busy
    hook_args = await hooks_args(root, MERGE_HOOKS, approved_hooks=approved_hooks, skip_hooks=skip_hooks)
    if not hook_args:
        await check_incoming_hooks(root, both, MERGE_HOOKS, approved_hooks=approved_hooks)
    if places and remember:
        await remember(places)
    await _move_to(root, both, hook_args=hook_args, expected_tip=ours, expected_ref=ref)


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
