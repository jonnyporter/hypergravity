"""Signing in to an agent, and where to get one that is not there.

A person signs in at the maker, with the maker's own program, and the sign in stays in that program.
Hypergravity asks the program to begin, shows the page or the code, and waits until it says that it
is done. It never sees a password and keeps nothing.

How that goes is one `Way` for each maker. It stands only here, so that it can be exchanged:

- Codex. OpenAI lets local and open source apps sign in through the app server, and says that this
  "has never been permitted for commercial or hosted services" (learn.chatgpt.com/docs/app-server).
  Those need "Sign in with ChatGPT" (developers.openai.com/siwc). It gives the app a key of its own,
  which goes to `codex app-server` in its environment. So besides the way here, only the
  surroundings that the catalog gives to Codex would change.
- Antigravity. Google allows to put another surface on the unmodified program through the Agent
  Client Protocol (antigravity.google/terms, section 6), and that has a question for signing in.
- Claude Code. Anthropic does not let other apps offer its sign in as a part of their own
  (code.claude.com/docs/en/legal-and-compliance). So there is no page and no code of ours in it. The
  button only starts the program's own `claude auth login`, unchanged, as if the person had typed it in
  Terminal. The program opens the page in the browser and keeps the sign in to itself. That works on
  the Mac where the program is, and nowhere else.
"""

from __future__ import annotations

import asyncio
import os
import re
import select
import signal
import struct
import subprocess
import sys
import textwrap
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel

from .. import platform, words
from ..lifecycle import CommandRegistry
from ..platform import desktop
from ..starting import startable, system_reason

if not platform.IS_WINDOWS:
    import fcntl
    import pty
    import termios
else:
    fcntl = None  # type: ignore[assignment]
    pty = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]
from .acp import start_acp
from .adapters import ADAPTERS
from .codex import start_codex
from .process import AgentProblem, RpcError, RpcPeer, run
from .programs import has_agents_override, opener

# Where the person is who signs in.
Where = Literal["mac", "phone"]

LONGEST_SECONDS = 600.0
# So long the answer to "Sign in" waits, so that it has the page or the code already.
_SOON_SECONDS = 20.0


class SignIn(BaseModel):
    """Somebody is signing in, or it did not work out."""

    state: Literal["starting", "waiting", "failed"]
    on: Where
    # The page of the maker. On the Mac it is open already, on the phone the person opens it.
    link: str | None = None
    # What the person types on that page.
    code: str | None = None
    line: str


class Install(BaseModel):
    """The maker's own way to get a program."""

    page: str
    # Empty where there is only the page.
    command: str


# The ChatGPT app has Codex inside, so who does not use Terminal needs nothing else. An older app
# with the name Codex has become that one.
APP_PAGES = {
    "Claude": "https://claude.com/download",
    "ChatGPT": "https://chatgpt.com/download",
    "Codex": "https://chatgpt.com/download",
    "Gemini": "https://gemini.google/mac/",
}
INSTALL = {
    spec.id: Install(page=spec.install_page, command=spec.install_command or "")
    for spec in ADAPTERS.values()
    if spec.install_page
}
# What the person types after the name of the program.
SIGN_IN = {spec.id: spec.sign_in for spec in ADAPTERS.values() if spec.sign_in}

_COLOURS = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# An address, or something as long as a key.
_PRIVATE = re.compile(r"[^\s@]@[^\s@]+\.[^\s@]|[\w-]{32}")
_FAILED = re.compile(r"^(log|sign).?in failed:?\s*", re.I)
# Whole once something else comes after it.
_ADDRESS = re.compile(r"https://[^\s\"'<>]+(?=[\s\"'<>])")
_CODES_ARE_OFF = re.compile(
    r"device code (login is not enabled|request failed with status 40[34])", re.I
)


class Show(Protocol):
    """Shows the person what to do now."""

    def __call__(self, line: str, link: str | None = None, code: str | None = None) -> None: ...


@dataclass(frozen=True)
class Way:
    """How a person signs in to the agent of one maker."""

    maker: str
    places: tuple[Where, ...]
    # Comes back once the person is signed in. Raises `AgentProblem` with the reason if that failed.
    go: Callable[[str, dict[str, str], Where, Show], Awaitable[None]]


async def nothing(_: str, __: dict[str, Any]) -> Any:
    return None


async def _open(page: str, env: dict[str, str]) -> bool:
    """Shows a page in the browser of this Mac."""
    if (program := opener()) is None:
        if sys.platform == "darwin" or has_agents_override():
            return False
        return await asyncio.to_thread(desktop.open_page, page)
    try:
        return (await run([program, page], env))[0] == 0
    except OSError:  # It took too long, too.
        return False


def _page(link: str, maker: str, *hosts: str) -> str:
    """Only a page of the maker is opened or shown, whatever the program says."""
    parts = urlsplit(link)
    host = parts.hostname or ""
    if parts.scheme != "https" or not any(host == h or host.endswith(f".{h}") for h in hosts):
        raise AgentProblem(words.not_a_page_of(maker))
    return link


def as_plain(said: str) -> str:
    """Some programs colour what they say, also when nobody sees it."""
    said = _COLOURS.sub("", said)
    return "".join(c if c.isprintable() or c == "\n" else " " for c in said).strip()


def in_short(said: str, most: int = 90) -> str | None:
    """The first line of what a program says, unless there could be a name or a key in it."""
    line = as_plain(said).split("\n")[0]
    if _PRIVATE.search(line):
        return None
    return textwrap.shorten(line, most, placeholder="").rstrip(" .:,") or None


def as_sentence(problem: AgentProblem) -> str | None:
    """What it says. When a program ends, that is its last line, which can be anything."""
    if problem.redacted:
        return None
    said = in_short(str(problem), 300)
    return f"{said}." if said else None


def _why(maker: str, problem: str) -> AgentProblem:
    if reason := in_short(problem):
        return AgentProblem(words.not_let_in_because(maker, reason))
    return AgentProblem(words.not_let_in(maker))


async def _with_codex(program: str, env: dict[str, str], on: Where, show: Show) -> None:
    """The sign in of Codex itself: a page on the Mac, a page and a code on every other device."""
    maker = "OpenAI"
    ended: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()

    async def notice(method: str, params: dict[str, Any]) -> None:
        # Can come before the answer to the question that began it.
        if method == "account/login/completed" and not ended.done():
            ended.set_result(params)

    peer = await start_codex(program, env, str(Path.home()), nothing, notice)
    login: str | None = None
    try:
        kind = "chatgpt" if on == "mac" else "chatgptDeviceCode"
        begun = await peer.ask("account/login/start", {"type": kind})
        login = begun["loginId"]
        if on == "mac":
            page = _page(begun["authUrl"], maker, "openai.com", "chatgpt.com")
            is_open = await _open(page, env)
            show(words.page_is_open(maker) if is_open else words.open_the_page(maker), page)
        else:
            page = _page(begun["verificationUrl"], maker, "openai.com", "chatgpt.com")
            show(words.type_the_code(maker), page, begun["userCode"].strip())
        result = await peer.until(ended)
        login = None
        if not result.get("success"):
            raise _why(maker, str(result.get("error") or ""))
        if not (await peer.ask("account/read", {"refreshToken": False})).get("account"):
            raise AgentProblem(words.not_let_in(maker))
    except RpcError as exc:
        if _CODES_ARE_OFF.search(str(exc)):
            raise AgentProblem(words.NO_CODES_ALLOWED) from exc
        raise _why(maker, str(exc)) from exc
    finally:
        await asyncio.shield(_let_go(peer, login))


async def _let_go(peer: RpcPeer, login: str | None = None) -> None:
    if login is not None:
        with suppress(AgentProblem, RpcError):
            await peer.ask("account/login/cancel", {"loginId": login}, limit=3)
    await peer.close()


async def _as_typed(argv: list[str], env: dict[str, str], hears: Callable[[str], None]) -> int:
    """Runs a program in a terminal that nobody sees, tells what it says, and gives the number it ends with."""
    if platform.IS_WINDOWS:
        return await _in_a_console(startable(argv, env.get("PATH", "")), env, hears)
    assert pty is not None and fcntl is not None and termios is not None
    ours, theirs = pty.openpty()
    # So wide that an address stays in one line.
    fcntl.ioctl(theirs, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 4000, 0, 0))
    loop = asyncio.get_running_loop()
    ended = False

    def listen() -> None:
        while True:
            if select.select([ours], [], [], 0.2)[0]:
                try:
                    piece = os.read(ours, 65536)
                except OSError:  # Its last one has let go of the terminal.
                    return
                if not piece:
                    return
                loop.call_soon_threadsafe(hears, piece.decode("utf-8", "replace"))
            elif ended:
                return

    try:
        process = await asyncio.create_subprocess_exec(
            *argv, cwd=str(Path.home()), env={**env, "TERM": "xterm-256color"},
            stdin=theirs, stdout=theirs, stderr=theirs, start_new_session=True,
        )  # fmt: skip
    except OSError as exc:
        os.close(ours)
        raise AgentProblem(f"{argv[0]} couldn’t start: {system_reason(exc)}.") from exc
    finally:
        os.close(theirs)
    listening = loop.run_in_executor(None, listen)
    try:
        await asyncio.to_thread(CommandRegistry.shared().started, process.pid)
        return await process.wait()
    finally:
        if process.returncode is None:
            with suppress(OSError):
                os.killpg(process.pid, signal.SIGKILL)
        ended = True
        await asyncio.shield(asyncio.gather(process.wait(), listening, return_exceptions=True))
        os.close(ours)


# A title for the window, and where the next words go on the screen.
_TITLE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_NEXT_LINE = re.compile(r"\x1b\[\d*(?:;\d*)?H")
_NOT_WHOLE = re.compile(r"\x1b(?:\[[0-9;?]*|\][^\x07\x1b]*)?$")


async def _in_a_console(argv: list[str], env: dict[str, str], hears: Callable[[str], None]) -> int:
    """The same on Windows, where a terminal is a console that belongs to a program."""
    import winpty
    from winpty.enums import Backend

    about = {**env, "TERM": "xterm-256color"}
    console = winpty.PTY(4000, 50, backend=Backend.ConPTY)
    try:
        console.spawn(
            argv[0], cmdline=subprocess.list2cmdline(argv[1:]), cwd=str(Path.home()),
            env="\0".join(f"{key}={value}" for key, value in sorted(about.items())) + "\0",
        )  # fmt: skip
    except Exception as exc:  # It has an error of its own, which is no OSError.
        raise AgentProblem(f"{argv[0]} couldn’t start: {str(exc).rstrip('.')}.") from exc
    pid, loop, ended = int(console.pid or 0), asyncio.get_running_loop(), False

    def listen() -> int:
        kept = ""
        while not ended:
            if piece := console.read(blocking=False):
                kept = _NEXT_LINE.sub("\n", _TITLE.sub("", kept + piece))
                rest = _NOT_WHOLE.search(kept)
                at = rest.start() if rest else len(kept)
                loop.call_soon_threadsafe(hears, kept[:at])
                kept = kept[at:]
            elif not console.isalive():
                break
            else:
                time.sleep(0.03)
        return console.get_exitstatus() or 0

    listening = asyncio.ensure_future(asyncio.to_thread(listen))
    try:
        await asyncio.to_thread(CommandRegistry.shared().started, pid)
        return await asyncio.shield(listening)
    finally:
        if not listening.done():
            await asyncio.to_thread(platform.kill_process_tree, pid)
        ended = True
        await asyncio.shield(asyncio.gather(listening, return_exceptions=True))
        await asyncio.to_thread(CommandRegistry.shared().finished, pid)


async def _with_claude(program: str, env: dict[str, str], on: Where, show: Show) -> None:
    """The sign in of Claude Code itself. What the program says is read for the address of its page, for a person whose
    browser did not open, and for the reason when it did not work out. It is kept nowhere."""
    maker = "Anthropic"
    said, page = "", None

    def hears(piece: str) -> None:
        nonlocal said, page
        said = (said + _COLOURS.sub("", piece))[-20_000:]
        if page is None and (found := _ADDRESS.search(said)):
            with suppress(AgentProblem):
                page = _page(found[0], maker, "claude.ai", "claude.com", "anthropic.com")
                show(words.page_is_open(maker), page)

    show(words.page_is_open(maker))
    number = await _as_typed([program, *SIGN_IN["claude"]], env, hears)
    if number:
        last = next((line for line in reversed(as_plain(said).split("\n")) if line.strip()), "")
        raise _why(maker, _FAILED.sub("", last.strip()))
    if (await run([program, "auth", "status"], env))[0]:
        raise AgentProblem(words.not_let_in(maker))


async def _with_antigravity(program: str, env: dict[str, str], on: Where, show: Show) -> None:
    """Antigravity opens the page of Google by itself, and answers once the person is signed in."""
    maker = "Google"
    home = str(Path.home())
    peer = await start_acp([program, "acp"], "Antigravity", env, home, nothing, nothing)
    try:
        show(words.page_is_open(maker))
        await peer.ask("authenticate", {"methodId": "oauth-personal"}, limit=None)
    except RpcError as exc:
        if "SUBSCRIPTION_REQUIRED" in str(exc):
            raise AgentProblem(words.NEEDS_A_PLAN) from exc
        raise _why(maker, str(exc)) from exc
    finally:
        await asyncio.shield(_let_go(peer))


WAYS = {
    "claude": Way("Anthropic", ("mac",), _with_claude),
    "codex": Way("OpenAI", ("mac", "phone"), _with_codex),
    # Its way without a browser asks for a code that Google shows. That code is the sign in itself,
    # and Hypergravity does not pass a sign in on.
    "antigravity": Way("Google", ("mac",), _with_antigravity),
}


class SignIns:
    """Who is signing in right now, one for each agent at most."""

    def __init__(self, done: Callable[[str], None]) -> None:
        self._done = done
        self._now: dict[str, SignIn] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._begun: dict[str, asyncio.Event] = {}
        self._lock = asyncio.Lock()

    def of(self, id: str) -> SignIn | None:
        return self._now.get(id)

    def task_of(self, id: str) -> asyncio.Task[None] | None:
        return self._tasks.get(id)

    async def start(
        self,
        id: str,
        program: str,
        env: dict[str, str],
        on: Where,
        *,
        way_id: str | None = None,
        still_current: Callable[[], bool] | None = None,
    ) -> asyncio.Task[None] | None:
        """Begins, and comes back when there is something to show. Returns `None` if cancelled by caller check."""
        async with self._lock:
            if still_current is not None and not still_current():
                return None
            now = self._now.get(id)
            # Whoever presses again on the Mac has closed the page and gets a new one. The code for
            # the phone stays, because somebody may be typing it.
            goes_on = ("starting",) if on == "mac" else ("starting", "waiting")
            if now is None or now.on != on or now.state not in goes_on:
                await self._end(id)
                if still_current is not None and not still_current():
                    return None
                way = WAYS[way_id or id]
                line = words.asks_the_maker(way.maker)
                self._now[id] = SignIn(state="starting", on=on, line=line)
                self._begun[id] = asyncio.Event()
                self._tasks[id] = asyncio.create_task(self._run(id, way, program, env, on))
            begun = self._begun[id]
            task = self._tasks.get(id)
        with suppress(TimeoutError):
            await asyncio.wait_for(begun.wait(), _SOON_SECONDS)
        return task

    async def stop(self, id: str) -> None:
        async with self._lock:
            await self._end(id)

    async def stop_task(self, id: str, task: asyncio.Task[None]) -> None:
        """Stop only the sign-in task started by a caller, never a replacement."""
        async with self._lock:
            if self._tasks.get(id) is task:
                await self._end(id)

    def drop(self, id: str) -> None:
        """It is not needed any more. Its program ends in the background."""
        self._now.pop(id, None)
        if task := self._tasks.get(id):
            task.cancel()

    async def close(self) -> None:
        async with self._lock:
            await asyncio.gather(*(self._end(id) for id in list(self._tasks)))

    async def _end(self, id: str) -> None:
        self.drop(id)
        if task := self._tasks.pop(id, None):
            await asyncio.gather(task, return_exceptions=True)

    async def _run(
        self, id: str, way: Way, program: str, env: dict[str, str], on: Where
    ) -> None:
        current_task = asyncio.current_task()
        begun = self._begun[id]
        # The time only counts once there is something to do. Before that the questions have limits.
        patience = asyncio.timeout(None)

        def is_active() -> bool:
            return self._tasks.get(id) is current_task and id in self._now

        def show(line: str, link: str | None = None, code: str | None = None) -> None:
            if not is_active():
                return
            self._now[id] = SignIn(state="waiting", on=on, link=link, code=code, line=line)
            patience.reschedule(asyncio.get_running_loop().time() + LONGEST_SECONDS)
            begun.set()

        try:
            async with patience:
                await way.go(program, env, on, show)
        except TimeoutError:
            problem = words.nobody_signed_in(round(LONGEST_SECONDS / 60))
        except AgentProblem as exc:
            problem = as_sentence(exc) or words.not_let_in(way.maker)
        except (AttributeError, LookupError, OSError, TypeError, ValueError):
            problem = words.not_let_in(way.maker)  # It answered in another way than we know.
        else:
            if is_active():
                self._now.pop(id, None)
                self._done(id)
            return
        finally:
            begun.set()
        if not is_active():
            return
        self._now[id] = SignIn(state="failed", on=on, line=problem)
        # After a while nobody wants to know that any more.
        await asyncio.sleep(LONGEST_SECONDS)
        if is_active():
            self._now.pop(id, None)
