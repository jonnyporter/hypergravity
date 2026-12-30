"""Runs git, with the person's own programs around it and without ever waiting for a password."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from itertools import pairwise
from pathlib import Path
from typing import Any

from . import platform
from .agents.programs import search_path
from .config import without_git_above
from .hyg.words import span
from .starting import own_group, startable

GIT_UNAVAILABLE = 127


class GitProblem(RuntimeError):
    """Something did not work, said in words for the person."""


_elsewhere: ContextVar[dict[str, str] | None] = ContextVar("elsewhere", default=None)


@contextmanager
def with_store(store: Path, folder: Path) -> Iterator[None]:
    """In here git works on this folder with a repository that lies somewhere else."""
    before = _elsewhere.set({"GIT_DIR": str(store), "GIT_WORK_TREE": str(folder)})
    try:
        yield
    finally:
        _elsewhere.reset(before)


async def start(
    argv: list[str], folder: str | Path, *, takes_input: bool = False, env: dict[str, str] | None = None
) -> asyncio.subprocess.Process:
    if argv[0] == "git":
        # That setting names a program, and what is in a folder must not start one by itself.
        argv = ["git", "-c", "core.fsmonitor=false", *argv[1:]]
    # The person's own PATH, for hooks, for signing and for how git signs in.
    path = await search_path()
    return await asyncio.create_subprocess_exec(
        *startable(argv, path),
        cwd=str(folder),
        env={
            **os.environ,
            "PATH": path,
            "GIT_TERMINAL_PROMPT": "0",
            "GH_PROMPT_DISABLED": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            **without_git_above(),
            **(_elsewhere.get() or {}),
            **(env or {}),
        },
        stdin=asyncio.subprocess.PIPE if takes_input else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **own_group(),
    )


async def talk(process: asyncio.subprocess.Process, given: bytes | None = None) -> tuple[bytes, bytes]:
    """Everything a program says. One that ends before it has read what it is given is no fault: git does so outside a repository.

    `communicate` raises then, because uvloop, which the helper runs on, has closed the pipe by itself already.
    """
    if given is None:
        return await process.communicate()
    stdin, stdout, stderr = process.stdin, process.stdout, process.stderr
    assert stdin is not None and stdout is not None and stderr is not None

    async def tell() -> None:
        with suppress(RuntimeError, BrokenPipeError, ConnectionResetError):
            stdin.write(given)
            await stdin.drain()
        with suppress(RuntimeError):
            stdin.close()

    _, out, err = await asyncio.gather(tell(), stdout.read(), stderr.read())
    await process.wait()
    return out, err


async def end(process: asyncio.subprocess.Process) -> None:
    """Asked to end, git takes its lock files away. Killed, it leaves them behind."""
    if platform.IS_WINDOWS:
        platform.kill_process_tree(process.pid, grace_seconds=0.2)
        with suppress(TimeoutError, OSError):
            await asyncio.wait_for(process.wait(), 2.0)
        return
    for how, patience in ((signal.SIGTERM, 2.0), (platform.SIGKILL, None)):
        platform.signal_process_group(process.pid, how)
        try:
            await asyncio.wait_for(process.wait(), patience)
            break
        except TimeoutError:
            continue


def is_plain(path: str) -> bool:
    """Whether a path with "/" means on this computer just what it says. For Windows a colon names a drive or another
    stream of a file, dots and spaces at the end of a name do not count, and `git~1` can be .git."""
    return not platform.IS_WINDOWS or not (
        re.search(r"[\\:]", path)
        or any(re.fullmatch(r"git~\d+|.*[. ]", part, re.IGNORECASE) for part in path.split("/") if part != ".")
    )


def _own_paths(argv: list[str], out: str) -> str:
    """Git for Windows says where a folder is with "/". Everybody else there writes the same folder the other way."""
    if "rev-parse" in argv:
        looks_for = r"^(?:[A-Za-z]:|/)/[^\r\n]*"
    elif ("worktree", "list") in pairwise(argv):
        looks_for = r"(?:^|(?<=[\n\0]))(?:worktree )?(?:[A-Za-z]:|/)/[^\r\n\0]*" if "--porcelain" in argv else r"(?!)"
    else:
        return out
    return re.sub(looks_for, lambda found: found[0].replace("/", "\\"), out, flags=re.MULTILINE)


def _junctions(folder: Path) -> list[tuple[str, str]]:
    found, left = [], [str(folder)]
    while left:
        with suppress(OSError), os.scandir(left.pop()) as entries:
            for entry in entries:
                if entry.is_junction():
                    found.append((entry.path, os.readlink(entry.path).removeprefix("\\\\?\\")))
                elif entry.is_dir(follow_symlinks=False):
                    left.append(entry.path)
    return found


def _let_go(junctions: list[tuple[str, str]]) -> None:
    for link, _ in junctions:
        os.rmdir(link)


def _tie_again(junctions: list[tuple[str, str]]) -> None:
    import _winapi

    for link, to in junctions:
        if os.path.isdir(os.path.dirname(link)) and not os.path.lexists(link):
            with suppress(OSError):
                _winapi.CreateJunction(to, link)


async def _without_its_locks(folder: str | Path, env: dict[str, str] | None, began: float) -> None:
    """Git takes them away by itself on the Mac, see `end`. Windows does not let go of one that another git still has."""
    with suppress(GitProblem, OSError):
        code, out, _ = await run(["git", "rev-parse", "--path-format=absolute", "--git-dir"], folder, limit=5, env=env)
        for name in ("index.lock", "HEAD.lock") if code == 0 else ():
            lock = Path(out.strip(), name)
            if lock.stat().st_ctime >= began:
                lock.unlink()


async def run(
    argv: list[str],
    folder: str | Path,
    *,
    limit: float = 30,
    given: str | None = None,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    began = time.time()
    if platform.IS_WINDOWS and argv[0] == "git" and ("worktree", "remove") in pairwise(argv):
        # For a folder that is gone already Git only compares the letters, and it writes "/" itself.
        argv = [*argv[:-1], argv[-1].replace("\\", "/")]
        # Git goes through a junction as if it was a folder, and would delete what lies elsewhere.
        links = await asyncio.to_thread(_junctions, Path(folder, argv[-1]))
        if links:
            await asyncio.to_thread(_let_go, links)
            try:
                return await run(argv, folder, limit=limit, given=given, env=env)
            finally:
                await asyncio.to_thread(_tie_again, links)
    try:
        process = await start(argv, folder, takes_input=given is not None, env=env)
    except (FileNotFoundError, PermissionError, NotADirectoryError) as exc:
        if argv[0] != "git":
            raise
        if not os.path.isdir(folder):
            return 128, "", "The session folder wasn’t found."  # words: draft
        # Optional probes can still read the folder. Required operations must report the failure.
        return GIT_UNAVAILABLE, "", "Git couldn’t start. Check its installation and try again."  # words: draft
    try:
        out, err = await asyncio.wait_for(talk(process, given.encode() if given is not None else None), limit)
    except BaseException as exc:
        await end(process)
        if platform.IS_WINDOWS and argv[0] == "git" and "rev-parse" not in argv:
            await _without_its_locks(folder, env, began)
        if isinstance(exc, TimeoutError):
            raise GitProblem(f"{Path(argv[0]).name} timed out after {span(limit)}.") from exc
        raise
    told = out.decode("utf-8", "replace")
    if platform.IS_WINDOWS and argv[0] == "git":
        told = _own_paths(argv, told)
    return process.returncode or 0, told, err.decode("utf-8", "replace")


async def ask(folder: str | Path, *args: str, **more: Any) -> str | None:
    """What git answers, or `None` if it has no answer."""
    code, out, _ = await run(["git", *args], folder, **more)
    return out.strip() if code == 0 else None


async def do(folder: str | Path, *args: str, **more: Any) -> str:
    code, out, err = await run(["git", *args], folder, **more)
    if code != 0:
        raise GitProblem(in_words(err or out))
    return out.strip()


def in_words(text: str) -> str:
    """The lines that say what was wrong, without the hints around them."""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    low = text.lower()
    # Old Git prints only the three-commit usage instead of a merge result.
    if "git merge-tree <base-tree> <branch1> <branch2>" in low and "--write-tree" not in low:
        return "Update to Git 2.38 or newer and try the merge again."
    if "could not read username" in low or "permission denied (publickey" in low or "authentication failed" in low:
        return "Git couldn’t sign in to the remote. Run `git push` once in Terminal to sign in."
    if "[rejected]" in low or "non-fast-forward" in low:
        return "The remote branch has newer commits. Pull them first."
    if "please tell me who you are" in low:
        return "Git needs your name and email. Set `git config --global user.name` and `user.email` in Terminal."
    kept = [line for line in lines if not line.startswith("hint:")]
    return " ".join(kept[-4:])[:600] or "Git failed without an error message."
