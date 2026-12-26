"""What becomes of the work in a folder: own copies, commits, pushes, pull requests, and the way
back to before a message.

Only the person starts these, from an app or from `hyg`. No model can call them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .agents.programs import find_program, search_path
from .config import get_db_path
from .files.hiding import COULD_HOLD_KEYS, brings_keys, looks_secret
from .git_run import GitProblem, in_words
from .git_run import ask as _ask
from .git_run import do as _do
from .git_run import run as _run
from .git_run import with_store
from .hyg.words import span
from .words import files_named

_MARK = re.compile(rb"^(?:<{7}|\|{7}|>{7}) ", re.MULTILINE)
_SNAPSHOTS = "refs/hypergravity"
_BRANCHES = "hyg"
_LEFT_OUT = "Too large, left out: "
_LARGEST_IN_SNAPSHOT = 20 * 1024 * 1024
# A file that is only in the cloud. Reading it would load it.
_IS_ELSEWHERE = 0x40000000
_restoring = asyncio.Lock()
# How large a folder without Git may be, and what is not kept of it.
_MOST_KEPT_FILES, _MOST_KEPT_BYTES = 20_000, 500 * 1024 * 1024

# What tools fill, and fill again when it is needed: packages, builds and caches. This is the one list of
# it. It is not kept for the way back, and it is deleted with a copy that is taken away.
TOOL_FOLDERS = {
    ".build", ".cache", ".dart_tool", ".gradle", ".mypy_cache", ".next", ".nox", ".nuxt", ".parcel-cache", ".pytest_cache",
    ".ruff_cache", ".svelte-kit", ".swiftpm", ".tox", ".turbo", ".venv", "DerivedData", "Pods", "__pycache__", "node_modules", "venv",
}  # fmt: skip
# Other things have these names too, so a file next to the folder has to say which tool fills it.
_BUILT_FROM = {
    "build": ("CMakeLists.txt", "build.gradle", "build.gradle.kts", "package.json", "pubspec.yaml", "pyproject.toml", "setup.py"),
    "dist": ("package.json", "pyproject.toml", "setup.py"),
    "out": ("package.json",),
    "target": ("Cargo.toml", "pom.xml"),
}
_FILES_MADE_AGAIN = re.compile(r"(\.DS_Store|\.coverage|\.eslintcache|.*\.(pyc|tsbuildinfo))")
_NOT_KEPT = TOOL_FOLDERS | {".DS_Store", ".hypergravity"}
# So much is compared with the project before a copy is taken away. With more in it, it goes to the Trash.
_MOST_COMPARED_FILES, _MOST_COMPARED_BYTES = 2_000, 16 * 1024 * 1024
_TRASH = "/usr/bin/trash"
# The same for macOS 14, which does not have that program.
_TRASH_BEFORE = """
ObjC.import("Foundation")
function run(paths) {
    if (!$.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(paths[0]), null, null)) throw "It stays"
}
"""


class PullRequest(BaseModel):
    url: str
    number: int
    state: str
    title: str = ""


class GitState(BaseModel):
    is_repo: bool = False
    branch: str | None = None
    main_branch: str | None = None
    has_commits: bool = False
    # Where it would be pushed to, without any password that may stand in the address.
    remote: str | None = None
    # Commits that are only on this Mac.
    unpushed: int = 0
    # Commits the main branch does not have.
    ahead_of_main: int = 0
    # Commits others have pushed to this branch meanwhile.
    behind: int = 0
    last_commit: str | None = None
    is_own_copy: bool = False
    # For such a copy: what the folder it was made from is on, and how much that lacks.
    original_branch: str | None = None
    ahead_of_original: int = 0
    can_open_pull_request: bool = False
    pull_request: PullRequest | None = None


class RestoredFile(BaseModel):
    path: str
    change: Literal["back", "removed"]


class Restore(BaseModel):
    files: list[RestoredFile] = Field(default_factory=list)


def _plain_remote(url: str | None) -> str | None:
    if not url:
        return None
    if found := re.match(r"[a-z+]+://(?:[^/]*@)?([^/:]+)(?::\d+)?/(.*)", url.strip()):
        url = f"{found[1]}/{found[2]}"
    return re.sub(r"\.git$", "", re.sub(r"^[^@/]+@([^:/]+):", r"\1/", url.strip()))


async def _remote_of(folder: str | Path, branch: str | None) -> str | None:
    """The name of the server this branch goes to: its own, else origin, else the only one."""
    if branch and (own := await _ask(folder, "config", "--get", f"branch.{branch}.remote")):
        if own != ".":
            return own
    names = (await _ask(folder, "remote") or "").splitlines()
    return "origin" if "origin" in names else names[0] if len(names) == 1 else None


async def _main_branch(folder: str | Path) -> str | None:
    if head := await _ask(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD"):
        return head.removeprefix("origin/")
    usual = await _ask(folder, "config", "--get", "init.defaultBranch")
    for name in ("main", "master", "develop", "trunk", *([usual] if usual else [])):
        if await _ask(folder, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}") is not None:
            return name
    return None


async def current_branch(folder: str | Path) -> str | None:
    return await _ask(folder, "symbolic-ref", "--short", "HEAD")


async def project_of(folder: str) -> str:
    """The main folder of the repository, which all of its copies share. Without Git the folder itself."""
    found = await _ask(folder, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir", "--show-toplevel")
    if found is None:
        return os.path.realpath(folder)
    own, common, root = found.split("\n")
    if own == common:
        return os.path.realpath(root)
    return os.path.realpath(Path(common).parent if Path(common).name == ".git" else common)


async def tip_of(folder: str | Path, branch: str) -> str | None:
    return await _ask(folder, "rev-parse", "--verify", "--quiet", f"{branch}^{{commit}}")


async def takes_pull_requests(folder: str | Path) -> bool:
    """Whether the repository is on GitHub, and there is a program that can make one."""
    server = await _remote_of(folder, await current_branch(folder))
    return await _is_on_github(_plain_remote(await _ask(folder, "remote", "get-url", server or "origin")))


async def _is_on_github(remote: str | None) -> bool:
    return (remote or "").startswith("github.com/") and bool(find_program("gh", await search_path()))


async def _count(folder: str | Path, commits: str) -> int:
    return int(await _ask(folder, "rev-list", "--count", commits) or 0)


async def state_of(
    folder: str, *, with_pull_request: bool = False, copy_of: str | None = None
) -> GitState:
    if await _ask(folder, "rev-parse", "--is-inside-work-tree") != "true":
        return GitState()
    branch = await _ask(folder, "symbolic-ref", "--short", "HEAD")
    server = await _remote_of(folder, branch)
    main, remote, last, upstream = await asyncio.gather(
        _main_branch(folder),
        _ask(folder, "remote", "get-url", server or "origin"),
        _ask(folder, "log", "-1", "--format=%s"),
        _ask(folder, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"),
    )
    state = GitState(
        is_repo=True,
        branch=branch,
        main_branch=main,
        has_commits=last is not None,
        remote=_plain_remote(remote),
        last_commit=last or None,
        is_own_copy=is_our_copy(folder),
    )
    if not state.has_commits:
        return state
    base = f"origin/{main}" if main and await _ask(
        folder, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{main}"
    ) is not None else main
    if base and branch != main:
        state.ahead_of_main = await _count(folder, f"{base}..HEAD")
    if upstream:
        state.unpushed, state.behind = await asyncio.gather(
            _count(folder, f"{upstream}..HEAD"), _count(folder, f"HEAD..{upstream}")
        )
    elif state.remote:
        state.unpushed = await _count(folder, f"{base}..HEAD" if base else "HEAD")
    if copy_of and (there := await _ask(copy_of, "rev-parse", "--verify", "HEAD")):
        state.original_branch = await _ask(copy_of, "symbolic-ref", "--short", "HEAD")
        state.ahead_of_original = await _count(folder, f"{there}..HEAD")
    if await _is_on_github(state.remote):
        state.can_open_pull_request = branch is not None and branch != main
        if with_pull_request and state.can_open_pull_request:
            state.pull_request = await _pull_request(folder)
    return state


async def _pull_request(folder: str) -> PullRequest | None:
    try:
        code, out, _ = await _run(
            ["gh", "pr", "view", "--json", "url,number,state,title"], folder, limit=15
        )
        return PullRequest(**json.loads(out)) if code == 0 else None
    except (GitProblem, ValueError):
        return None


# Committing and sending


class NothingToCommit(GitProblem):
    def __init__(self) -> None:
        super().__init__("Nothing to commit.")


class BothSides(GitProblem):
    """A merge is under way, and nobody has decided yet what stays. Nothing was done."""

    def __init__(self, files: list[str]) -> None:
        super().__init__(
            f"Both versions from the merge are still in {files_named(files)}, so nothing was committed. "
            "Choose which version to keep, or ask the agent."
        )
        self.files = files


class LooksSecret(GitProblem):
    def __init__(self, path: str) -> None:
        super().__init__(
            f"{path} may contain secrets. Nothing was committed. "
            "Add it to .gitignore or commit it in Terminal."
        )
        self.path = path


async def commit(folder: str, message: str, *, only: list[str] | None = None) -> str:
    """Commits everything that has changed in the folder, and gives back the short name of it.
    With `only`, just these files, as seen from the root. Everything else stays as it is."""
    message = message.strip()
    if not message:
        raise GitProblem("Enter a commit message.")
    if await _ask(folder, "symbolic-ref", "--quiet", "HEAD") is None:
        raise GitProblem("This folder isn’t on a branch. Nothing was committed. Create a branch first.")
    await check_repositories(folder, only)
    if undecided := [path for path, _ in await unmerged(folder)]:
        # Git takes a file that is added for decided, also when both sides still stand in it.
        if left := await with_marks(await _do(folder, "rev-parse", "--show-toplevel"), undecided):
            raise BothSides(left)
    if only is not None:
        return await _commit_only(folder, message, only)
    new = await _do(folder, "ls-files", "--others", "--exclude-standard", "-z", "--", ".")
    # Added by hand before, but in no commit yet. Of some of them Git has only the name so far.
    for where in (["--cached"], []):
        new += await _ask(folder, "diff", *where, "--name-only", "--diff-filter=A", "--relative", "-z", "--", ".") or ""
    refuse_secrets(new.split("\0"))
    known = await _ask(
        folder, "diff", "--name-only", "--diff-filter=M", "--no-renames", "--relative", "-z", "HEAD", "--",
        *COULD_HOLD_KEYS,
    ) or ""  # fmt: skip
    await _refuse_new_keys(folder, known.split("\0"))
    await _do(folder, "add", "--all", "--", ".")
    if await _ask(folder, "diff", "--cached", "--quiet", "--", ".") is not None:
        raise NothingToCommit
    # In a part of a repository, what waits for a commit elsewhere in it stays out of this one.
    only = ["--", "."] if await _ask(folder, "rev-parse", "--show-prefix") else []
    # Hooks may run tests and formatters.
    await _do(folder, "commit", "--file=-", *only, given=message, limit=600)
    return await _do(folder, "rev-parse", "--short", "HEAD")


def refuse_secrets(new: list[str]) -> None:
    if secret := [path for path in new if looks_secret(path)]:
        raise LooksSecret(secret[0])


async def unmerged(folder: str) -> list[tuple[str, str]]:
    """The files in which Git could not decide, as seen from the root, and which side did what."""
    told = await _do(folder, "status", "--porcelain=v2", "-z", "--untracked-files=no")
    entries = [entry.split(" ", 10) for entry in told.split("\0") if entry.startswith("u ")]
    return [(entry[10], entry[1]) for entry in entries]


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


async def _refuse_new_keys(folder: str, known: list[str]) -> None:
    """Some projects have such files in Git, with values that everybody may see. Then only a new secret is refused."""
    for path in known:
        if not looks_secret(path):
            continue
        _, before, _ = await _run(["git", "cat-file", "blob", f"HEAD:./{path}"], folder)
        try:
            after = await asyncio.to_thread((Path(folder) / path).read_bytes)
        except OSError:
            continue
        if brings_keys(path, before.encode(), after):
            raise LooksSecret(path)


async def refuse_keys_in(folder: str, base: str, tip: str) -> None:
    """For commits that somebody else has made. A key that a later one has taken out again is still in the history."""
    root = await _do(folder, "rev-parse", "--show-toplevel")
    told = await _do(
        root, "log", "--format=%x01%H", "--name-only", "--no-renames", "--diff-filter=AM", "-z", f"{base}..{tip}",
        "--", *COULD_HOLD_KEYS,
    )  # fmt: skip
    for change in told.split("\x01")[1:]:
        commit, *paths = change.split("\0")
        for path in filter(looks_secret, (path.strip("\n") for path in paths)):
            is_known, before, _ = await _run(["git", "cat-file", "blob", f"{base}:{path}"], root)
            _, after, _ = await _run(["git", "cat-file", "blob", f"{commit.strip()}:{path}"], root)
            if is_known != 0 or brings_keys(path, before.encode(), after.encode()):
                raise LooksSecret(path)


async def check_repositories(folder: str, only: list[str] | None = None) -> None:
    """Git adds just the number of a commit for another repository, even if files there are open, and nobody
    who gets that number has the repository, unless Git knows it as a submodule."""
    told = await _do(
        folder, "status", "--porcelain=v2", "-z", "--no-renames", "--untracked-files=all", "--ignore-submodules=none"
    )
    for entry in told.split("\0"):
        if entry.startswith("? ") and entry.endswith("/"):
            # words: draft
            path, how = entry[2:-1], "Move it out of this project, or add it to .gitignore."
        elif entry.startswith("1 ") and re.fullmatch(r"S.(M.|.U)", entry.split(" ", 3)[2]):
            path, how = entry.split(" ", 8)[-1], "Commit changes there first."
        else:
            continue
        if only is None or any(file == path or file.startswith(path + "/") for file in only):
            raise GitProblem(f"{path} is a separate Git repository. Nothing was committed. {how}")


async def _commit_only(folder: str, message: str, paths: list[str]) -> str:
    root = await _do(folder, "rev-parse", "--show-toplevel")
    changed: list[str] = []
    new: list[str] = []
    for at in range(0, len(paths), 500):
        told = await _do(
            root, "--literal-pathspecs", "status", "--porcelain=v2", "-z", "--untracked-files=all", "--no-renames",
            "--", *paths[at : at + 500],
        )  # fmt: skip
        for entry in filter(None, told.split("\0")):
            # A kind, then what Git knows about the file, and the path at the end.
            path = entry[2:] if entry[0] == "?" else entry.split(" ", 10 if entry[0] == "u" else 8)[-1]
            changed.append(path)
            if entry[0] == "?" or "A" in entry[2:4]:
                new.append(path)
    if not changed:
        raise NothingToCommit
    refuse_secrets(new)
    await _refuse_new_keys(root, [path for path in changed if path not in new])
    listed = "\0".join(f":(literal){path}" for path in changed)
    from_list = ("--pathspec-from-file=-", "--pathspec-file-nul")
    await _do(root, "add", "--all", *from_list, given=listed)
    await _do(root, "commit", "--only", f"--message={message}", *from_list, given=listed, limit=600)
    return await _do(root, "rev-parse", "--short", "HEAD")


async def push(folder: str, branch: str | None = None) -> str:
    """Never by force. The branch the folder is on, or another one. Gives back where it went."""
    branch = branch or await current_branch(folder)
    if branch is None:
        raise GitProblem("This folder isn’t on a branch. Nothing was pushed.")
    server = await _remote_of(folder, branch) or "origin"
    remote = _plain_remote(await _ask(folder, "remote", "get-url", server))
    if remote is None:
        raise GitProblem("No remote is set for this project. Add one with `git remote add origin`.")
    await _do(folder, "push", "--set-upstream", server, f"refs/heads/{branch}:refs/heads/{branch}", limit=300)
    return f"{remote}, {branch}"


async def new_branch(folder: str, name: str) -> str:
    name = branch_name(name)
    if not name:
        raise GitProblem("Enter a branch name.")
    await _do(folder, "switch", "--create", name)
    return name


async def open_pull_request(folder: str, title: str, body: str, *, draft: bool) -> PullRequest:
    state = await state_of(folder, with_pull_request=True)
    if state.pull_request and state.pull_request.state == "OPEN":
        await push(folder)
        return state.pull_request
    if state.branch is None:
        # words: draft
        raise GitProblem("This folder isn’t on a branch. No pull request was opened. Create a branch first.")
    if state.branch == state.main_branch:
        raise GitProblem(f"You’re on {state.branch}. Create a branch first.")
    if not state.can_open_pull_request:
        raise GitProblem("Pull requests require a project on GitHub with the `gh` command installed and signed in.")
    if state.main_branch and state.ahead_of_main == 0:
        raise GitProblem("No new commits for a pull request yet.")
    if not title.strip():
        raise GitProblem("Enter a pull request title.")
    for place in ("remotes/origin", "heads") if state.main_branch and state.branch else ():
        base = f"refs/{place}/{state.main_branch}"
        if await _ask(folder, "rev-parse", "--verify", "--quiet", base) is not None:
            await refuse_keys_in(folder, base, state.branch or "HEAD")
            break
    await push(folder)
    words = ["gh", "pr", "create", "--title", title.strip(), "--body-file", "-"]
    words += ["--head", state.branch or ""] + (["--draft"] if draft else [])
    code, out, err = await _run(words, folder, given=body, limit=60)
    if code != 0:
        raise GitProblem(_said_by_gh(err or out))
    if made := await _pull_request(folder):
        return made
    url = next((w for w in out.split() if w.startswith("https://")), "")
    number = url.rsplit("/", 1)[-1]
    return PullRequest(
        url=url, number=int(number) if number.isdigit() else 0, state="OPEN", title=title.strip()
    )


def _said_by_gh(text: str) -> str:
    """What the program of GitHub says is not what Git says, also when both mean the sign-in."""
    if "gh auth" in text or "HTTP 401" in text:
        # words: draft
        return "You’re not signed in to GitHub. Run `gh auth login` in Terminal, then try again."
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # words: draft
    return " ".join(lines[-4:])[:600] or "GitHub didn’t open the pull request and gave no reason."


# A copy of its own


def branch_name(words: str) -> str:
    """Words as the name of a branch. Slashes and dots stay where git allows them."""
    name = re.sub(r"[^\w./-]+", "-", words.strip().lower(), flags=re.ASCII)
    name = re.sub(r"-{2,}|\.{2,}|/{2,}", lambda m: m[0][0], name)
    return "/".join(p.strip("-.").removesuffix(".lock") for p in name.split("/") if p.strip("-."))[:60].strip("-./")


def copies_folder() -> Path:
    return get_db_path().parent / "worktrees"


def _same_file(here: Path, there: Path) -> bool:
    """Never follow a link into the copy we are about to remove."""
    if there.parent.resolve() != there.parent or here.parent.resolve() != here.parent:
        return False
    left, right = here.lstat(), there.lstat()
    if left.st_mode != right.st_mode or left.st_size != right.st_size:
        return False
    if stat.S_ISLNK(left.st_mode):
        return os.readlink(here) == os.readlink(there)
    if not stat.S_ISREG(left.st_mode):
        return False
    with here.open("rb") as a, there.open("rb") as b:
        while chunk := a.read(1024 * 1024):
            if chunk != b.read(len(chunk)):
                return False
        return not b.read(1)


def _is_made_again(folder: Path) -> bool:
    if folder.name in TOOL_FOLDERS or (folder / "CACHEDIR.TAG").is_file():
        return True
    if not any((folder.parent / file).is_file() for file in _BUILT_FROM.get(folder.name, ())):
        return False
    # No tool makes keys or settings, so somebody has put them there.
    return not any(looks_secret(name) or ".local" in name for _, _, names in os.walk(folder) for name in names)


def _only_here(root: Path, project: Path, ignored: list[str]) -> tuple[str | None, list[Path]]:
    """The first file that no tool makes again and that the project does not have in the same form, and
    the folders of tools. Large folders are not read, they count as such a file."""
    found: str | None = None
    made: list[Path] = []
    files, size = _MOST_COMPARED_FILES, _MOST_COMPARED_BYTES
    left = [root / path.rstrip("/") for path in sorted(ignored, reverse=True)]
    while left:
        place = left.pop()
        path = place.relative_to(root)
        if any(part in TOOL_FOLDERS for part in path.parts[:-1]):
            continue
        try:
            if place.is_dir() and not place.is_symlink():
                if _is_made_again(place):
                    made.append(place)
                elif files > 0:
                    left += sorted(place.iterdir(), reverse=True)
                else:
                    found = found or str(path)
            elif found is None and not _FILES_MADE_AGAIN.fullmatch(place.name):
                files, size = files - 1, size - place.lstat().st_size
                if files < 0 or size < 0 or not _same_file(place, project / path):
                    found = str(path)
            else:
                files -= 1
        except OSError:
            found = found or str(path)
    return found, made


async def holds_repositories(folder: str) -> bool:
    """Even a clean repository inside of it can have branches and files that are nowhere else."""
    entries = await _do(folder, "ls-files", "--stage", "-z")
    for entry in entries.split("\0"):
        if entry.startswith("160000 "):
            place = Path(folder) / entry.split("\t", 1)[1]
            if place.is_symlink() or (place.is_dir() and any(place.iterdir())):
                return True
    return False


async def to_trash(path: str) -> bool:
    """A person can take it out again there. Tests have a folder of their own for it."""
    if folder := os.environ.get("HYPERGRAVITY_TRASH"):
        await asyncio.to_thread(shutil.move, path, folder)
        return True
    command = [_TRASH, path]
    if not os.access(_TRASH, os.X_OK):
        command = ["/usr/bin/osascript", "-l", "JavaScript", "-e", _TRASH_BEFORE, path]
    try:
        code, _, _ = await _run(command, Path(path).parent, limit=120)
    except GitProblem as exc:
        if "timed out after " in str(exc):
            raise GitProblem(
                f"Moving to the Trash timed out after {span(120)}."  # words: draft
            ) from exc
        raise
    return code == 0 and not os.path.lexists(path)


async def make_copy(folder: str, session_id: str) -> str:
    """A second working folder of the same repository, on a branch of its own. The place inside
    it that matches `folder` comes back. It is the same place each time for a session."""
    root = await _ask(folder, "rev-parse", "--show-toplevel")
    if root is None:
        raise GitProblem("Creating a copy requires a Git project.")
    if await _ask(folder, "rev-parse", "--verify", "HEAD") is None:
        raise GitProblem("Creating a copy requires at least 1 commit.")
    inside = await _do(folder, "rev-parse", "--show-prefix")
    short = session_id.replace("-", "")[:6]
    place = copies_folder() / f"{Path(root).name}-{short}"
    await asyncio.to_thread(place.parent.mkdir, mode=0o700, parents=True, exist_ok=True)
    branch, number = f"{_BRANCHES}/{short}", 2
    while await tip_of(root, f"refs/heads/{branch}") is not None:
        branch, number = f"{_BRANCHES}/{short}-{number}", number + 1
    await _do(root, "worktree", "add", "--quiet", "-b", branch, str(place), "HEAD", limit=300)
    return str((place / inside).resolve())


async def bring_back(folder: str, original: str) -> str:
    """Merges what was committed in a copy into the branch the original folder is on. Nothing
    stays half done: if both have changed the same lines, all is as before."""
    state = await state_of(folder, copy_of=original)
    if state.branch is None:
        # words: draft
        raise GitProblem("The copy isn’t on a branch. Nothing was merged. Create a branch there first.")
    if state.original_branch is None:
        # words: draft
        raise GitProblem(f"{Path(original).name} isn’t on a branch. Nothing was merged. Switch to a branch there first.")
    if await _do(folder, "status", "--porcelain"):
        raise GitProblem("Commit the changes first.")
    if state.ahead_of_original == 0:
        raise GitProblem(f"{state.original_branch} is already up to date.")
    if await _ask(original, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") is not None:
        raise GitProblem(f"A merge is in progress in {Path(original).name}. Finish it first.")
    await refuse_keys_in(folder, state.original_branch, state.branch)
    code, out, err = await _run(
        ["git", "merge", "--no-edit", "--no-overwrite-ignore", state.branch], original, limit=600
    )
    if code == 0:
        return state.original_branch
    clashes = (await _ask(original, "diff", "--name-only", "--diff-filter=U") or "").splitlines()
    if await _ask(original, "rev-parse", "--verify", "--quiet", "MERGE_HEAD") is not None:
        await _do(original, "merge", "--abort")
    if clashes:
        raise GitProblem(
            f"Clash in {files_named(clashes)}. Nothing was merged. "
            f"Ask the agent to merge {state.original_branch} into its branch, then try again."
        )
    if "would be overwritten" in err:
        raise GitProblem(
            f"Uncommitted changes in {Path(original).name} would be overwritten. "
            "Nothing was merged. Commit them first."
        )
    raise GitProblem(in_words(err or out))


def is_our_copy(folder: str) -> bool:
    return Path(folder).resolve().is_relative_to(copies_folder().resolve())


async def name_copy(folder: str, session_id: str, title: str) -> None:
    """Gives the branch the name of the work, as long as it still has the one it began with."""
    short = session_id.replace("-", "")[:6]
    old = await current_branch(folder)
    if not is_our_copy(folder) or old is None or not re.fullmatch(rf"{_BRANCHES}/{short}(-\d+)?", old):
        return
    if name := branch_name(" ".join(re.sub(r"[/.]", " ", title).split()[:6])):
        if await _ask(folder, "branch", "--move", old, f"{_BRANCHES}/{name}") is None:
            await _ask(folder, "branch", "--move", old, f"{_BRANCHES}/{name}-{short}")


async def why_keep_copy(folder: str) -> str | None:
    """What would be lost with the copy, or `None` if nothing would."""
    if not Path(folder).is_dir():
        return None
    if await _ask(folder, "status", "--porcelain") != "":
        return "it has uncommitted changes"
    if await holds_repositories(await _do(folder, "rev-parse", "--show-toplevel")):
        # words: draft
        return "it contains another Git repository"
    branch = await _ask(folder, "symbolic-ref", "--short", "HEAD")
    others = [f"--exclude={branch}"] if branch else []
    alone = await _ask(
        folder, "rev-list", "--count", "HEAD", "--not", *others, "--branches", "--remotes", "--tags"
    )
    return None if alone == "0" else "it has commits that aren’t anywhere else"


class Removed(BaseModel):
    """What became of a copy."""

    # A file that Git ignores was only there. So the rest of the copy is in the Trash.
    only_there: str | None = None


async def _ignored_only_here(root: str, common: str) -> tuple[str | None, list[Path]]:
    code, ignored, err = await _run(
        ["git", "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"], root
    )
    if code or err:
        raise GitProblem(in_words(err))
    return await asyncio.to_thread(
        _only_here, Path(root), Path(common).parent, list(filter(None, ignored.split("\0")))
    )


async def only_in_copy(folder: str) -> str | None:
    """The first ignored file that exists only in this copy, without moving or removing anything."""
    if not is_our_copy(folder) or not Path(folder).is_dir():
        return None
    root = await _do(folder, "rev-parse", "--show-toplevel")
    common = await _do(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    only_there, _ = await _ignored_only_here(root, common)
    return only_there


async def remove_copy(folder: str, *, has_landed: bool = False) -> Removed | None:
    """Only if nothing is lost with it, otherwise `None`. The branch stays when it has commits of its
    own, also when what is in them was merged in another way."""
    if not is_our_copy(folder) or not Path(folder).is_dir():
        return None
    if not has_landed and await why_keep_copy(folder):
        return None
    root = await _do(folder, "rev-parse", "--show-toplevel")
    branch = await _ask(folder, "symbolic-ref", "--short", "HEAD")
    common = await _do(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if await holds_repositories(root):
        return None
    only_there, made = await _ignored_only_here(root, common)
    if only_there is not None:
        if await _ask(root, "status", "--porcelain", "--ignore-submodules=none") != "":
            return None
        for place in made:
            await asyncio.to_thread(shutil.rmtree, place, ignore_errors=True)
        if not await to_trash(root):
            return None
    # Without force, so git itself refuses if something was written in the meantime. If the folder is in the
    # Trash already, this only takes the entry out of the list of folders.
    if await _ask(common, "worktree", "remove", root) is None and only_there is None:
        return None
    if branch and branch.startswith(f"{_BRANCHES}/"):
        await _ask(common, "branch", "--delete", branch)
    return Removed(only_there=only_there)


# The way back


def _store_of(folder: str | Path) -> Path:
    """Where the states of a folder without Git are kept. The folder itself stays as it is."""
    return get_db_path().parent / "kept" / hashlib.sha256(os.path.realpath(folder).encode()).hexdigest()[:24]


def _can_be_kept(folder: Path) -> bool:
    """Not more than so much is copied, and nobody looks through a whole home folder."""
    if Path.home().resolve().is_relative_to(folder):
        return False
    files = size = 0
    left = [str(folder)]
    while left:
        try:
            with os.scandir(left.pop()) as found:
                for entry in found:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in _NOT_KEPT and not os.path.lexists(os.path.join(entry.path, ".git")):
                            left.append(entry.path)
                        continue
                    here = entry.stat(follow_symlinks=False).st_size
                    files, size = files + 1, size + (here if here <= _LARGEST_IN_SNAPSHOT else 0)
                    if files > _MOST_KEPT_FILES or size > _MOST_KEPT_BYTES:
                        return False
        except OSError:
            continue
    return True


@asynccontextmanager
async def _place_for_states(folder: str, *, make: bool = False) -> AsyncIterator[bool]:
    """In here git finds the states of a folder: in its repository, or in a store of ours where
    there is none. Says whether there is such a place."""
    if await _ask(folder, "rev-parse", "--git-dir", limit=5) is not None:
        yield True
        return
    store, root = _store_of(folder), Path(folder).resolve()
    if make and not await asyncio.to_thread(_can_be_kept, root):
        yield False
        return
    if make and not (store / "HEAD").exists():
        store.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        await _do(store.parent, "init", "-q", "--bare", store.name)
        await _do(store.parent, f"--git-dir={store}", "config", "core.looseCompression", "0")
        (store / "info").mkdir(exist_ok=True)
        (store / "info" / "exclude").write_text("".join(f"{name}\n" for name in sorted(_NOT_KEPT)))
    if not (store / "HEAD").exists():
        yield False
        return
    with with_store(store, root):
        yield True


async def take_snapshot(folder: str, session_id: str, name: str) -> str | None:
    """Notes how all files are now, without touching the files, the index or any branch. The
    commit that holds them comes back, or `None` where that is not possible."""
    async with _place_for_states(folder, make=True) as is_possible:
        return await _take_snapshot(folder, session_id, name) if is_possible else None


async def _take_snapshot(folder: str, session_id: str, name: str) -> str:
    git_folder = await _do(folder, "rev-parse", "--path-format=absolute", "--git-dir")
    is_ours = os.path.realpath(git_folder) == os.path.realpath(_store_of(folder))
    left_out = await _left_out(folder)
    with tempfile.TemporaryDirectory(prefix="hypergravity-") as scratch:
        index = Path(scratch) / "index"
        # Starting from the real one, only what has changed is read again.
        real = Path(git_folder) / "index"
        if real.exists():
            await asyncio.to_thread(shutil.copy2, real, index)
        env = {
            "GIT_INDEX_FILE": str(index),
            "GIT_AUTHOR_NAME": "Hypergravity", "GIT_AUTHOR_EMAIL": "hypergravity@localhost",
            "GIT_COMMITTER_NAME": "Hypergravity", "GIT_COMMITTER_EMAIL": "hypergravity@localhost",
        }  # fmt: skip
        places = [".", *(f":(exclude,literal){path}" for path in left_out)]
        await _do(
            folder, "add", "--all", "--pathspec-from-file=-", "--pathspec-file-nul",
            given="\0".join(places), env=env, limit=20,
        )  # fmt: skip
        tree = await _do(folder, "write-tree", env=env)
        if is_ours:
            await asyncio.to_thread(shutil.move, index, real)
        note = "Hypergravity: the files before a message"
        if left_out:
            note += f"\n\n{_LEFT_OUT}{json.dumps(left_out)}"
        kept = await _do(folder, "commit-tree", tree, "-F", "-", given=note, env=env)
    await _do(folder, "update-ref", f"{_SNAPSHOTS}/{session_id}/{name}", kept)
    return kept


async def _left_out(folder: str) -> list[str]:
    """New files that are too large to be copied before each message, such as a model or a film, and those that are
    only in the cloud. Keys and passwords are never copied to another place. Of a file with keys that is in Git, the
    note has what was committed."""
    new, known = await asyncio.gather(
        _do(folder, "ls-files", "--others", "--exclude-standard", "-z", "--", "."),
        _do(folder, "ls-files", "--cached", "-z", "--", *COULD_HOLD_KEYS),
    )

    def look() -> list[str]:
        found = [path for path in known.split("\0") if looks_secret(path)]
        for path in filter(None, new.split("\0")):
            try:
                about = (Path(folder) / path).lstat()
            except OSError:
                continue
            is_too_large = about.st_size > _LARGEST_IN_SNAPSHOT or about.st_flags & _IS_ELSEWHERE
            if is_too_large or looks_secret(path):
                found.append(path)
        return found

    return await asyncio.to_thread(look)


async def _not_ours_to_remove(folder: str, then: str, paths: list[str]) -> set[str]:
    """Files that a snapshot does not hold although they may have been there: the large ones, and
    those that were ignored then. The rules for that can have changed since."""
    kept: set[str] = set()
    note = await _ask(folder, "log", "-1", "--format=%b", then) or ""
    if _LEFT_OUT in note:
        kept.update(json.loads(note.split(_LEFT_OUT, 1)[1]))
    prefix = await _ask(folder, "rev-parse", "--show-prefix") or ""
    listed = await _do(folder, "ls-tree", "-r", "--full-tree", "--name-only", "-z", then)
    rules = [p for p in listed.split("\0") if p.rsplit("/", 1)[-1] == ".gitignore"]
    if not rules or not paths:
        return kept
    git_folder = await _do(folder, "rev-parse", "--path-format=absolute", "--git-dir")
    with tempfile.TemporaryDirectory(prefix="hypergravity-") as scratch:
        for rule in rules:
            code, text, _ = await _run(["git", "show", f"{then}:{rule}"], folder)
            if code == 0:
                place = Path(scratch) / rule
                place.parent.mkdir(parents=True, exist_ok=True)
                place.write_text(text)
        _, out, _ = await _run(
            ["git", f"--git-dir={git_folder}", f"--work-tree={scratch}",
             "check-ignore", "--no-index", "--stdin", "-z"],
            scratch, given="\0".join(prefix + path for path in paths),
        )  # fmt: skip
    kept.update(path.removeprefix(prefix) for path in out.split("\0") if path)
    return kept


async def forget_snapshots(folder: str, session_id: str) -> None:
    async def forget(place: str | Path) -> None:
        names = await _ask(place, "for-each-ref", "--format=%(refname)", f"{_SNAPSHOTS}/{session_id}/", limit=5)
        for name in (names or "").splitlines():
            await _ask(place, "update-ref", "-d", name)

    if Path(folder).is_dir():
        await forget(folder)
    if (store := _store_of(folder)).is_dir():
        with with_store(store, store):
            await forget(store)
            if not await _ask(store, "for-each-ref", "--count=1"):
                await asyncio.to_thread(shutil.rmtree, store, ignore_errors=True)


@asynccontextmanager
async def _going_back(folder: str) -> AsyncIterator[None]:
    async with _restoring, _place_for_states(folder) as is_possible:
        if not is_possible:
            raise GitProblem("That file state is no longer available.")
        yield


async def _look_back(folder: str, session_id: str, name: str) -> tuple[Restore, str, str]:
    then = await _ask(folder, "rev-parse", "--verify", "--quiet", f"{_SNAPSHOTS}/{session_id}/{name}")
    if then is None:
        raise GitProblem("That file state is no longer available.")
    now = await _take_snapshot(folder, session_id, "now")
    told = await _do(
        folder, "diff", "--no-renames", "--raw", "--no-abbrev", "--relative", "-z", now, then, "--", "."
    )
    parts = told.split("\0")
    changes = [(about.split(), path) for about, path in zip(parts[::2], parts[1::2], strict=False) if path]
    # A repository inside this one is only a number here. What is in it was never noted.
    changes = [(about, path) for about, path in changes if "160000" not in (about[0][1:], about[1])]
    # Files with keys are left alone. Older notes still have them, and a value from then would go over the one from now.
    changes = [(about, path) for about, path in changes if not looks_secret(path)]
    gone = [path for about, path in changes if about[4] == "D"]
    kept = await _not_ours_to_remove(folder, then, gone)
    files = [
        RestoredFile(path=path, change="removed" if about[4] == "D" else "back")
        for about, path in changes
        if not (about[4] == "D" and path in kept)
    ]
    return Restore(files=files), then, now


async def look_back(folder: str, session_id: str, name: str) -> Restore:
    """What going back to a snapshot would change."""
    async with _going_back(folder):
        return (await _look_back(folder, session_id, name))[0]


async def go_back(folder: str, session_id: str, name: str) -> Restore:
    """Puts the files of the folder back as they were. Commits and branches stay as they are."""
    root = Path(folder).resolve()

    def remove(files: list[RestoredFile]) -> None:
        for file in files:
            path = root / file.path
            # Only a file, and only one that really lies in this folder.
            if file.change != "removed" or not path.parent.resolve().is_relative_to(root):
                continue
            if path.is_dir() and not path.is_symlink():
                continue
            path.unlink(missing_ok=True)
            for parent in path.parents:
                if parent == root or any(parent.iterdir()):
                    break
                parent.rmdir()

    async with _going_back(folder):
        found, then, now = await _look_back(folder, session_id, name)
        # First of all the way back from here, whatever happens next.
        await _do(folder, "update-ref", f"{_SNAPSHOTS}/{session_id}/undo", now)
        # What goes away goes first: a folder can be where a file has to be again.
        await asyncio.to_thread(remove, found.files)
        if back := [file.path for file in found.files if file.change == "back"]:
            await _do(
                folder, "restore", f"--source={then}", "--worktree", "--pathspec-from-file=-",
                "--pathspec-file-nul", given="\0".join(f":(literal){path}" for path in back), limit=120,
            )  # fmt: skip
    return found
