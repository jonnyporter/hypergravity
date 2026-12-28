"""Runs git, with the person's own programs around it and without ever waiting for a password."""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from .system import host as native
from .agents.programs import search_path
from .config import without_git_above
from .hyg.words import span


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
    if native.command_problem:
        raise GitProblem(native.command_problem)
    if argv[0] == "git":
        # That setting names a program, and what is in a folder must not start one by itself.
        argv = ["git", "-c", "core.fsmonitor=false", *argv[1:]]
    return await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(folder),
        env={
            **os.environ,
            # The person's own PATH, for hooks, for signing and for how git signs in.
            "PATH": await search_path(),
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
        start_new_session=True,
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
    for how, patience in ((signal.SIGTERM, 2.0), (native.force, None)):
        try:
            native.signal_tree(process.pid, how)
        except OSError:
            pass
        try:
            await asyncio.wait_for(process.wait(), patience)
            break
        except TimeoutError:
            continue


async def run(
    argv: list[str],
    folder: str | Path,
    *,
    limit: float = 30,
    given: str | None = None,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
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
        if isinstance(exc, TimeoutError):
            raise GitProblem(f"{Path(argv[0]).name} timed out after {span(limit)}.") from exc
        raise
    return process.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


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
    if "could not read username" in low or "permission denied (publickey" in low or "authentication failed" in low:
        return "Git couldn’t sign in to the remote. Run `git push` once in Terminal to sign in."
    if "[rejected]" in low or "non-fast-forward" in low:
        return "The remote branch has newer commits. Pull them first."
    if "please tell me who you are" in low:
        return "Git needs your name and email. Set `git config --global user.name` and `user.email` in Terminal."
    kept = [line for line in lines if not line.startswith("hint:")]
    return " ".join(kept[-4:])[:600] or "Git failed without an error message."
