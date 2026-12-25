"""Starts, watches and ends the program that runs a model.

Each loaded model has one program of its own. When it ends, all memory of the model is free, which
macOS guarantees and no library can. When the helper ends, for whatever reason, the program sees
its input close and ends too.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import secrets
import shutil
import signal
import tempfile
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..lmstudio import StreamEvent
from . import sandbox, words
from .find import Found

# A socket's whole path may have 104 characters.
_LONGEST_FOLDER = 90
_LINE_LIMIT = 64 * 1024 * 1024

ProgressCallback = Callable[[float], Awaitable[None]]


class EngineError(RuntimeError):
    """Something went wrong with a model. The text is for people."""


class LoadCancelled(EngineError):
    """A person stopped the loading."""


def private_folder(base: Path) -> Path:
    """An empty folder that only this user can open."""
    base = Path(os.path.realpath(base))
    try:
        if len(str(base)) <= _LONGEST_FOLDER:
            base.mkdir(parents=True, exist_ok=True, mode=0o700)
            folder = base / secrets.token_hex(4)
            folder.mkdir(mode=0o700)
            return folder
    except OSError:
        pass
    return Path(os.path.realpath(tempfile.mkdtemp(prefix="hg-")))


class Child:
    def __init__(
        self,
        program: Path,
        arguments: Callable[[Path], list[str]],
        *,
        base: Path,
        folders: Iterable[Path] = (),
        files: Iterable[Path] = (),
        env: dict[str, str] | None = None,
        cache_name: str = "",
    ) -> None:
        self.program = program
        self.own = private_folder(base)
        self._arguments = arguments
        self._folders, self._files = list(folders), list(files)
        self._env = env or {}
        self._cache_name = cache_name or program.name
        self._process: asyncio.subprocess.Process | None = None
        self._reading_errors: asyncio.Task[None] | None = None
        # The last things it complained about, for finding out why it ended. Never shown.
        self.complaints: deque[str] = deque(maxlen=60)

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process else None

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.returncode is None

    @property
    def exit_code(self) -> int | None:
        return self._process.returncode if self._process else None

    async def start(self) -> None:
        rules = sandbox.profile(
            self.program, folders=self._folders, files=self._files, own=self.own,
            cache_name=self._cache_name,
        )
        self._process = await asyncio.create_subprocess_exec(
            sandbox.SANDBOX_EXEC, "-p", rules, str(self.program), *self._arguments(self.own),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.own,
            env={"PATH": "/usr/bin:/bin", "TMPDIR": str(self.own), "LANG": "en_US.UTF-8", **self._env},
            # Ctrl-C in a terminal goes to the helper, which then ends this in order.
            start_new_session=True,
            limit=_LINE_LIMIT,
        )
        self._reading_errors = asyncio.create_task(self._read_errors())

    async def _read_errors(self) -> None:
        assert self._process and self._process.stderr
        try:
            while line := await self._process.stderr.readline():
                self.complaints.append(line.decode("utf-8", "replace").strip()[:500])
        except (ValueError, OSError):
            return

    async def lines(self) -> AsyncIterator[str]:
        assert self._process and self._process.stdout
        while line := await self._process.stdout.readline():
            yield line.decode("utf-8", "replace").rstrip("\n")

    async def write(self, text: str) -> None:
        assert self._process and self._process.stdin
        try:
            self._process.stdin.write(text.encode())
            await self._process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise EngineError(words.ENGINE_STOPPED) from exc

    async def wait(self) -> int:
        assert self._process
        return await self._process.wait()

    def kill(self) -> None:
        if self.alive and self._process:
            try:
                self._process.kill()
            except ProcessLookupError:
                pass

    async def end(self, goodbye: str = "", patience: float = 4.0) -> None:
        """Asks it to end, then makes it. Its folder goes too."""
        process = self._process
        try:
            if process is not None and process.returncode is None:
                if process.stdin and not process.stdin.is_closing():
                    if goodbye:
                        process.stdin.write(goodbye.encode())
                    else:
                        process.stdin.close()
                for step in (None, signal.SIGTERM, signal.SIGKILL):
                    if step is not None:
                        try:
                            process.send_signal(step)
                        except ProcessLookupError:
                            pass
                    try:
                        await asyncio.wait_for(asyncio.shield(process.wait()), patience)
                        break
                    except TimeoutError:
                        continue
        finally:
            self.kill()
            if self._reading_errors is not None:
                self._reading_errors.cancel()
            # Closes the pipes also when something still holds them open.
            transport = getattr(process, "_transport", None)
            if transport is not None:
                transport.close()
            shutil.rmtree(self.own, ignore_errors=True)

    def ran_out_of_memory(self) -> bool:
        told = " ".join(self.complaints).lower()
        return self.exit_code == -signal.SIGKILL or any(
            sign in told for sign in
            ("insufficient memory", "outofmemory", "out of memory", "failed to allocate", "unable to allocate")
        )


@dataclass(frozen=True)
class Helper:
    """A small model that guesses the next words of a large one, which then only checks them."""

    # A file for llama.cpp, a folder for MLX.
    path: str
    # How it guesses: `dflash2`, `dspark`, `mtp`, `eagle3` and so on.
    kind: str
    size: int


class Engine:
    """A loaded model. `LlamaEngine` and `MlxEngine` do the work."""

    kind = ""

    def __init__(self, found: Found, context_length: int, helper: Helper | None = None) -> None:
        self.found = found
        self.context_length = context_length
        self.helper = helper
        self.child: Child | None = None

    @property
    def alive(self) -> bool:
        return self.child is not None and self.child.alive

    async def start(self, progress: ProgressCallback) -> None:
        raise NotImplementedError

    def answer(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        conversation: str,
        effort: str = "",
    ) -> AsyncIterator[StreamEvent]:
        """`conversation` names the session, so that what was read for it can be told apart.

        `effort` is how hard it should think: see `thinking.py`.
        """
        raise NotImplementedError

    def hint(self, conversation: str, path: str, text: str) -> None:
        """The model is about to rewrite this file, so guesses about its next words can come from it."""

    async def read_ahead(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        conversation: str, effort: str = "",
    ) -> None:
        """Reads a conversation without answering. Stops at once when real work comes."""

    async def save(self, conversation: str) -> Path | None:
        """Writes what was read into a file in the engine's own folder."""
        return None

    async def restore(self, conversation: str, file: Path) -> bool:
        return False

    def memory_bytes(self) -> int:
        """What the model takes now, all of it in memory. 0 when it is not running."""
        return max(usage_of(self.child.pid)) if self.alive and self.child and self.child.pid else 0

    async def stop(self) -> None:
        if self.child is not None:
            await self.child.end()

    def cancel(self) -> None:
        """Ends it at once, in the middle of whatever it does."""
        if self.child is not None:
            self.child.kill()

    def why_ended(self) -> EngineError:
        out = self.child is not None and self.child.ran_out_of_memory()
        return EngineError(words.OUT_OF_MEMORY if out else words.ENGINE_STOPPED)


class _Usage(ctypes.Structure):
    """rusage_info_v4 from <sys/resource.h>, as far as it is needed."""

    _fields_ = [("uuid", ctypes.c_uint8 * 16), ("numbers", ctypes.c_uint64 * 35)]


_RESIDENT, _FOOTPRINT = 6, 7


def usage_of(pid: int) -> tuple[int, int]:
    """Memory that is resident, and what macOS counts as the program's own, both in bytes."""
    usage = _Usage()
    try:
        failed = ctypes.CDLL(None).proc_pid_rusage(pid, 4, ctypes.byref(usage))
    except (OSError, AttributeError):
        return 0, 0
    return (0, 0) if failed else (usage.numbers[_RESIDENT], usage.numbers[_FOOTPRINT])
