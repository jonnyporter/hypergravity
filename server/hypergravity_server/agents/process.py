"""A program that is spoken to in lines of JSON."""

from __future__ import annotations

import asyncio
import errno
import json
import os
import signal
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from .. import platform
from ..files.hiding import without_secrets
from ..lifecycle import CommandRegistry
from ..starting import end_those, own_group, runs_under, startable, system_reason
from ..words import clean_error, program_failed, strip_escapes

# One line can hold a whole file, or a picture.
_LONGEST_LINE = 64 * 1024 * 1024
# What Windows says when there is no folder to start something in.
_NO_SUCH_FOLDER = 267


class AgentProblem(RuntimeError):
    """Something went wrong with an agent, said in words for the person."""

    def __init__(self, message: str, *, redacted: bool = False) -> None:
        super().__init__(message)
        self.redacted = redacted


class SessionGone(Exception):
    """The agent no longer has the conversation it is asked to go on with."""


async def run(argv: list[str], env: dict[str, str], limit: float = 20, *, cwd: str | None = None) -> tuple[int, str, str]:
    """For a program that says something and ends: its number, what it said, and its problems."""
    process = await asyncio.create_subprocess_exec(
        *startable(argv, env.get("PATH", "")),
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **own_group(),
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), limit)
    except BaseException:
        platform.signal_process_group(process.pid, force=True)
        await process.wait()
        raise
    return process.returncode or 0, *(text.decode("utf-8", "replace").strip() for text in (out, err))


class AgentProcess:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process
        self._errors = bytearray()
        self.error_redacted = False
        self._error_task = asyncio.create_task(self._keep_errors())
        self._write_lock = asyncio.Lock()

    @classmethod
    async def start(cls, argv: list[str], *, cwd: str, env: dict[str, str]) -> AgentProcess:
        try:
            process = await asyncio.create_subprocess_exec(
                *startable(argv, env.get("PATH", "")),
                cwd=cwd,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=_LONGEST_LINE,
                **own_group(),
            )
        except OSError as exc:
            is_folder = exc.errno == errno.ENOENT or getattr(exc, "winerror", None) == _NO_SUCH_FOLDER
            if is_folder and cwd and not os.path.isdir(cwd) and os.path.isfile(argv[0]):
                raise AgentProblem(f"The folder {cwd} doesn’t exist.") from exc
            raise AgentProblem(f"{argv[0]} couldn’t start: {system_reason(exc)}.") from exc
        # So that the next helper can end it if this one crashes.
        child = cls(process)
        registered = asyncio.create_task(asyncio.to_thread(CommandRegistry.shared().started, process.pid))
        try:
            await asyncio.shield(registered)
        except BaseException:
            await asyncio.gather(registered, return_exceptions=True)
            await child.stop(patience=0.1)
            raise
        return child

    @property
    def live_pid(self) -> int | None:
        return self._process.pid if self.is_running else None

    @property
    def is_running(self) -> bool:
        return self._process.returncode is None

    async def _keep_errors(self) -> None:
        assert self._process.stderr is not None
        while chunk := await self._process.stderr.read(4096):
            self._errors += chunk
            del self._errors[:-4000]

    def last_error(self, limit: int = 300) -> str:
        """The last line it wrote about a problem, if any."""
        text = self._errors.decode("utf-8", "replace")
        for raw_line in reversed(text.splitlines()):
            raw_plain = strip_escapes(raw_line)
            if cleaned := clean_error(raw_line, limit):
                self.error_redacted = without_secrets(raw_plain) != raw_plain
                return cleaned
        self.error_redacted = False
        return ""

    async def send(self, message: dict[str, Any]) -> None:
        stdin = self._process.stdin
        assert stdin is not None
        async with self._write_lock:
            try:
                stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
                await stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass  # The end of its output says the same, with a reason.

    async def read(self) -> dict[str, Any] | None:
        """The next message, or `None` when it has ended."""
        assert self._process.stdout is not None
        while line := await self._process.stdout.readline():
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                return message
        return None

    def interrupt(self, *, in_its_words: dict[str, Any]) -> None:
        """What Ctrl-C does. Windows cannot send that to one program alone, so there it is told on its own channel."""
        if not self.is_running:
            return
        if not platform.IS_WINDOWS:
            self._process.send_signal(signal.SIGINT)
        elif (stdin := self._process.stdin) is not None and not stdin.is_closing():
            stdin.write(json.dumps(in_its_words).encode("utf-8") + b"\n")

    async def stop(self, *, patience: float = 3.0) -> None:
        """Lets it end by itself first, then ends it and everything it started."""
        under = await asyncio.to_thread(runs_under, self._process.pid) if platform.IS_WINDOWS else {}
        if self._process.stdin is not None and not self._process.stdin.is_closing():
            self._process.stdin.close()
        for number in (None, signal.SIGTERM, platform.SIGKILL):
            if number is not None:
                self._signal_group(number)
            try:
                await asyncio.wait_for(self._process.wait(), patience)
                break
            except TimeoutError:
                continue
        # What it started may still run, a server for instance.
        self._signal_group(signal.SIGTERM)
        end_those(under)
        await asyncio.to_thread(CommandRegistry.shared().finished, self._process.pid)
        self._error_task.cancel()
        await asyncio.gather(self._error_task, return_exceptions=True)

    def _signal_group(self, number: int) -> None:
        platform.signal_process_group(self._process.pid, number, force=(number == platform.SIGKILL))


Handler = Callable[[str, dict[str, Any]], Awaitable[Any]]


class RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class RpcPeer:
    """Questions and answers in both directions over one process (JSON-RPC)."""

    def __init__(
        self,
        process: AgentProcess,
        *,
        name: str,
        on_request: Handler | None,
        on_notice: Handler | None,
        stamp: dict[str, Any] | None = None,
    ) -> None:
        self.process = process
        self._name = name
        self._on_request = on_request
        self._on_notice = on_notice
        self._stamp = {"jsonrpc": "2.0"} if stamp is None else stamp
        self._next = 0
        # What it said about itself at the beginning.
        self.about: dict[str, Any] = {}
        self._waiting: dict[Any, asyncio.Future[Any]] = {}
        self._answers: set[asyncio.Task[None]] = set()
        self._reader = asyncio.create_task(self._read())

    def bind(self, request: Handler, notice: Handler) -> None:
        self._on_request, self._on_notice = request, notice

    async def ask(self, method: str, params: dict[str, Any], *, limit: float | None = 60) -> Any:
        self._next += 1
        number = self._next
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._waiting[number] = future
        if self._reader.done():
            self._fail_all()
        await self.process.send({**self._stamp, "id": number, "method": method, "params": params})
        try:
            return await asyncio.wait_for(future, limit)
        except TimeoutError as exc:
            raise AgentProblem(f"{self._name} didn’t respond.") from exc
        finally:
            self._waiting.pop(number, None)

    async def tell(self, method: str, params: dict[str, Any] | None = None) -> None:
        message = {**self._stamp, "method": method}
        if params is not None:
            message["params"] = params
        await self.process.send(message)

    async def until(self, future: asyncio.Future[Any]) -> Any:
        """Waits for something a notice will bring, but not longer than the program lives."""
        await asyncio.wait({future, self._reader}, return_when=asyncio.FIRST_COMPLETED)
        if future.done():
            return future.result()
        raise self._ended_error()

    async def close(self) -> None:
        for task in self._answers:
            task.cancel()
        await self.process.stop(patience=1.5)
        self._reader.cancel()
        await asyncio.gather(self._reader, *self._answers, return_exceptions=True)

    async def _read(self) -> None:
        try:
            while (message := await self.process.read()) is not None:
                if "method" in message:
                    params = message.get("params") or {}
                    if self._on_request is None or self._on_notice is None:
                        if "id" in message:
                            await self.process.send({**self._stamp, "id": message["id"],
                                                     "error": {"code": -32601, "message": "No session"}})
                        continue
                    if "id" in message:
                        task = asyncio.create_task(
                            self._answer(message["id"], message["method"], params)
                        )
                        self._answers.add(task)
                        task.add_done_callback(self._answers.discard)
                        # It has to be on the screen before the lines that follow it.
                        await asyncio.sleep(0)
                    else:
                        await self._on_notice(message["method"], params)
                elif (future := self._waiting.get(message.get("id"))) and not future.done():
                    if error := message.get("error"):
                        future.set_exception(
                            RpcError(int(error.get("code") or 0), str(error.get("message") or ""))
                        )
                    else:
                        future.set_result(message.get("result"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail_all(exc)
            raise
        finally:
            self._fail_all()

    def _ended_words(self, cause: Exception | None = None) -> str:
        detail = (str(cause or "") or self.process.last_error()).rstrip()
        opening = f"{self._name} stopped unexpectedly."  # words: draft
        return program_failed(opening, detail, empty=opening)

    def _ended_error(self, cause: Exception | None = None) -> AgentProblem:
        cause_text = str(cause or "").rstrip()
        detail = cause_text or self.process.last_error()
        is_redacted = (
            (bool(cause_text) and without_secrets(cause_text) != cause_text)
            or (not cause_text and bool(getattr(self.process, "error_redacted", False)))
        )
        opening = f"{self._name} stopped unexpectedly."  # words: draft
        return AgentProblem(program_failed(opening, detail, empty=opening), redacted=is_redacted)

    def _fail_all(self, cause: Exception | None = None) -> None:
        for future in self._waiting.values():
            if not future.done():
                future.set_exception(self._ended_error(cause))

    async def _answer(self, number: Any, method: str, params: dict[str, Any]) -> None:
        reply: dict[str, Any] = {**self._stamp, "id": number}
        try:
            assert self._on_request is not None
            reply["result"] = await self._on_request(method, params)
        except asyncio.CancelledError:
            raise
        except RpcError as exc:
            reply["error"] = {"code": exc.code, "message": str(exc)}
        except Exception as exc:
            reply["error"] = {"code": -32603, "message": str(exc)}
        await self.process.send(reply)
