"""Where the files with keys are, and what Git does with them. A new copy of a project gets its own."""

from __future__ import annotations

import asyncio
import os
import re
import stat
import time
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..git_run import ask, run
from ..platform import at
from ..git_work import TOOL_FOLDERS, copies_folder
from . import disk
from .hiding import EXAMPLE_WORDS, looks_like_env
from .spots import Refused, Spot, find, relative

# More than a file with names and values ever has.
LARGEST = 256 * 1024
_MOST_FILES = 60
# In a folder without Git nobody says what belongs to the project. So this has to be enough.
_MOST_WALKED, _WALKS = 50_000, 3.0
# What such a file, or an example of one, can be called. What of it really is one is decided here.
_COULD_BE = tuple(f":(icase,glob)**/{name}" for name in (".env*", "*.env", "env.*", "*.env.*"))
# Endings of other files that only have one of the words in their name.
_NO_EXAMPLE = {"ts", "tsx", "js", "mjs", "cjs", "json", "yaml", "yml", "toml", "py", "rb", "go", "md", "txt", "sh"}


@dataclass(frozen=True)
class Kept:
    """The files with values in a folder, by what Git does with them, and the examples of such files."""

    in_git: list[str]
    left_out: list[str]
    # Git would take these along with everything else.
    open: list[str]
    examples: list[str]
    has_git: bool
    # Without Git here a folder can hold many projects. For their files: the folder of the project each belongs to.
    projects: dict[str, str] = field(default_factory=dict)

    @property
    def paths(self) -> list[str]:
        return _sorted({*self.in_git, *self.left_out, *self.open})[:_MOST_FILES]


def _sorted(paths: set[str]) -> list[str]:
    return sorted(paths, key=lambda path: (path.count("/"), path))


async def files_with_keys(root: str) -> Kept:
    in_git, new, left_out = await asyncio.gather(
        listed(root, "--cached", "--", *_COULD_BE),
        listed(root, "--others", "--exclude-standard"),
        # A folder that is left out as a whole, such as the one with all packages, is not looked into.
        listed(root, "--others", "--ignored", "--exclude-standard", "--directory"),
    )
    has_git = in_git is not None and new is not None
    if not has_git:
        new = await asyncio.to_thread(walk, root)

    def there(paths: list[str]) -> list[str]:
        named = {unicodedata.normalize("NFC", path) for path in paths}
        return _sorted({path for path in named if os.path.isfile(os.path.join(root, path))})[:_MOST_FILES]

    def sort() -> Kept:
        all_of = [in_git or [], left_out or [], new or []]
        values = (there([path for path in paths if looks_like_env(path)]) for paths in all_of)
        examples = there([path for paths in all_of for path in paths if made_from(path)])
        projects = {} if has_git else projects_of(root, [path for path in new or [] if _is_named_so(path)])
        return Kept(*values, examples, has_git, projects)

    kept = await asyncio.to_thread(sort)
    return await _as_their_projects_say(root, kept) if kept.projects else kept


def _is_named_so(path: str) -> bool:
    return looks_like_env(path) or made_from(path) is not None


def projects_of(root: str, paths: Iterable[str]) -> dict[str, str]:
    """For each file that belongs to a project further down: the folder of that project. What is theirs isn't
    the folder's: Git goes by their own rules there, and nobody asked for them."""
    is_project: dict[str, bool] = {}
    found: dict[str, str] = {}
    for path in paths:
        folder = os.path.dirname(path)
        while folder and path not in found:
            if folder not in is_project:
                is_project[folder] = os.path.lexists(os.path.join(root, folder, ".git"))
            if is_project[folder]:
                found[path] = folder
            folder = os.path.dirname(folder)
    return found


async def _as_their_projects_say(root: str, kept: Kept) -> Kept:
    """Asks Git in each project about its own files. The folder above knows nothing about them."""
    theirs: dict[str, list[str]] = {}
    for path in kept.open:
        if path in kept.projects:
            theirs.setdefault(kept.projects[path], []).append(path)
    few = asyncio.Semaphore(6)

    async def look(project: str, paths: list[str]) -> tuple[set[str], set[str]]:
        folder, inside = os.path.join(root, project), [relative(path, project) for path in paths]
        async with few:
            in_git = set(await listed(folder, "--cached", "--", *(f":(literal){path}" for path in inside)) or [])
            asked = "".join(f"{path}\0" for path in inside)
            out = set((await run(["git", "check-ignore", "-z", "--stdin"], folder, given=asked))[1].split("\0"))
        named = dict(zip(inside, paths, strict=True))
        return {named[path] for path in in_git if path in named}, {named[path] for path in out - in_git if path in named}

    answers = await asyncio.gather(*(look(project, paths) for project, paths in theirs.items()))
    in_git = {path for answer in answers for path in answer[0]}
    left_out = {path for answer in answers for path in answer[1]}
    return replace(
        kept,
        in_git=_sorted({*kept.in_git, *in_git}),
        left_out=_sorted({*kept.left_out, *left_out}),
        open=[path for path in kept.open if path not in in_git and path not in left_out],
    )


async def keep_out_of_git(root: str, kept: Kept) -> Kept:
    """Git leaves these files out from now on, in this clone only. So nobody else sees the line, and nobody takes
    the file along with everything else."""
    if not kept.open or not kept.has_git:
        return kept
    where, inside = await asyncio.gather(
        ask(root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"),
        ask(root, "rev-parse", "--show-prefix"),
    )
    if where is None or inside is None:
        return kept
    lines = [re.sub(r"([\\*?\[ ])", r"\\\1", f"/{inside}{path}").encode() for path in kept.open if "\n" not in path]

    def add() -> None:
        place = Path(where)
        place.parent.mkdir(exist_ok=True)
        before = place.read_bytes() if place.exists() else b""
        new = [line + b"\n" for line in lines if line not in before.split(b"\n")]
        with open(place, "ab") as file:
            file.writelines([b"\n", *new] if new and before and not before.endswith(b"\n") else new)

    await asyncio.to_thread(add)
    # The rules of the project count more. When they want such a file in Git, it stays open.
    asked = "".join(f"{path}\0" for path in kept.open)
    now = (await run(["git", "check-ignore", "-z", "--stdin"], root, given=asked))[1].split("\0")
    left_out = [path for path in kept.open if path in now]
    return replace(
        kept, left_out=[*kept.left_out, *left_out], open=[path for path in kept.open if path not in left_out]
    )


async def bring_keys(project: str, copy: str) -> None:
    """A new copy has only what is in Git. Without these files its programs would not start."""
    here, there = await asyncio.gather(*(ask(folder, "rev-parse", "--show-toplevel") for folder in (project, copy)))
    if here is None or there is None:
        return
    kept = await keep_out_of_git(here, await files_with_keys(here))
    for path in kept.left_out:
        try:
            await asyncio.to_thread(clone, here, there, path)
        except (Refused, OSError):
            continue


def clone(here: str, there: str, path: str) -> bool:
    """The same file in a copy, when that has the folder for it but not the file. What a link leads to becomes a
    file there, so that nothing done in the copy changes it."""
    if not os.path.isdir(os.path.join(there, os.path.dirname(path))):
        return False
    to = find(there, path, follows=False)
    if os.path.lexists(to.full) or not Path(to.full).is_relative_to(copies_folder().resolve()):
        return False
    real = os.path.realpath(os.path.join(here, path))
    found = disk.read(Spot(os.path.dirname(real), os.path.basename(real)), LARGEST)
    if found.data is None:
        return False
    disk.make(to, found.data, is_private=True)
    at.chmod(to.full, stat.S_IMODE(os.stat(real).st_mode) & 0o666)
    return True


def made_from(path: str) -> str | None:
    """For an example, what is made from it: `.env.local` from `.env.local.example`. For all others nothing."""
    folder, name = os.path.split(path)
    parts = [part for part in name.split(".") if part]
    left = [part for part in parts if part.lower() not in EXAMPLE_WORDS]
    if len(left) == len(parts) or not left or parts[-1].lower() in _NO_EXAMPLE:
        return None
    name = ("." if left[0].lower() == "env" else "") + ".".join(left)
    made = f"{folder}/{name}" if folder else name
    return made if looks_like_env(made) else None


async def listed(folder: str, *how: str) -> list[str] | None:
    code, out, _ = await run(["git", "ls-files", "-z", *how], folder, limit=60)
    return [path for path in out.split("\0") if path] if code == 0 else None


def walk(root: str) -> list[str]:
    found: list[str] = []
    until = time.monotonic() + _WALKS
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(name for name in folders if name not in TOOL_FOLDERS and name != ".git")
        inside = relative(folder, root)
        here = "" if inside == "." else inside
        found += [f"{here}/{name}" if here else name for name in sorted(names) if name != ".DS_Store"]
        if len(found) > _MOST_WALKED or time.monotonic() > until:
            break
    return found[:_MOST_WALKED]
