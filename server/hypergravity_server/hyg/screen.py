"""What `hyg` writes, and the keys it reads.

The answer goes to the standard output, everything else to the standard error, so that
`hyg "..." > notes.md` keeps only the answer.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import select
import shutil
import signal
import sys
import time
from collections.abc import Callable
from typing import Self, TextIO

from .. import platform
from .prose import Prose
from .words import lines_changed, plain, span

if not platform.IS_WINDOWS:
    import termios
    import tty
else:
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

_CLEAR = "\r\x1b[2K"
_TURNS = "◜◝◞◟"
_MAX_WIDTH = 100


def _shows(stream: TextIO) -> bool:
    return stream.isatty() and os.environ.get("TERM") != "dumb"


class Screen:
    def __init__(self, out: TextIO | None = None, err: TextIO | None = None) -> None:
        self.out, self.err = out or sys.stdout, err or sys.stderr
        no_color = bool(os.environ.get("NO_COLOR"))
        self.is_live = _shows(self.err)
        self.has_color = self.is_live and not no_color
        self.answers_live = _shows(self.out)
        self._answer_color = self.answers_live and not no_color
        from .theme import chosen

        self._colors = chosen() if self.has_color else {}
        self._prose: Prose | None = None
        self._raw_open = False
        self._last = ""
        self._status: tuple[str, float | None] | None = None
        self._drawn = False
        self._turn = 0
        self.is_asking = False

    @property
    def width(self) -> int:
        return max(20, min(_MAX_WIDTH, shutil.get_terminal_size().columns))

    # ------------------------------------------------------------------ colours

    def _paint(self, text: str, start: str, end: str) -> str:
        return f"\x1b[{start}m{text}\x1b[{end}m" if self.has_color and text else text

    def dim(self, text: str) -> str:
        return self._paint(text, "2", "22")

    def bold(self, text: str) -> str:
        return self._paint(text, "1", "22")

    def good(self, text: str) -> str:
        return self._paint(text, self._colors.get("good", "32"), "39")

    def bad(self, text: str) -> str:
        return self._paint(text, self._colors.get("bad", "31"), "39")

    def accent(self, text: str) -> str:
        return self._paint(text, self._colors.get("accent", "38;5;105"), "39")

    def counts(self, added: int, removed: int) -> str:
        parts = []
        if added:
            parts.append(self.good(f"+{added:,}"))
        if removed:
            parts.append(self.bad(f"-{removed:,}"))
        return " ".join(parts)

    # -------------------------------------------------------------------- lines

    def say(self, text: str = "", kind: str = "note") -> None:
        """One or more whole lines. A change of kind gets an empty line in between."""
        self.end_answer()
        self._hide_status()
        if self._last and self._last != kind:
            self.err.write("\n")
        self._last = kind
        self.err.write(text + "\n")
        self.err.flush()

    def tell(self, text: str = "") -> None:
        """A line that is the result of a command, so it goes where answers go."""
        self.out.write(text + "\n")
        self.out.flush()

    def answer(self, piece: str) -> None:
        """A piece of the answer, as it arrives."""
        piece = plain(piece)
        if not self.answers_live:
            if piece:
                self.out.write(piece)
                self.out.flush()
                self._raw_open = not piece.endswith("\n")
            return
        self._hide_status()
        if self._prose is None:
            if self._last:
                self.out.write("\n")
            self._last = "answer"
            self._prose = Prose(self._write_out, self.width, color=self._answer_color)
        self._prose.feed(piece)

    def _write_out(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()

    @property
    def is_answering(self) -> bool:
        return self._prose is not None or self._raw_open

    def end_answer(self) -> None:
        if self._prose is not None:
            self._prose.end()
            self._prose = None
        elif self._raw_open:
            self._write_out("\n")
            self._raw_open = False

    # ------------------------------------------------------------------- status

    def status(self, words: str | None, since: float | None = None) -> None:
        """What it does now, on a line of its own that is written over again and again."""
        self._status = (words, since) if words else None
        self.draw()

    def draw(self) -> None:
        # The end of an answer that is still growing stays where it is.
        busy = self.is_asking or (self.answers_live and self._prose is not None)
        if not self.is_live or self._status is None or busy:
            if not busy:
                self._hide_status()
            return
        words, since = self._status
        self._turn += 1
        took = f", {span(time.monotonic() - since)}" if since is not None else ""
        head, _, rest = words.partition("\n")
        line = f"{head}{took}"
        if rest:
            line += f"  {rest}"
        room = self.width - 3
        if len(line) > room:
            line = line[: room - 1].rstrip() + "…"
        mark = _TURNS[self._turn // 2 % len(_TURNS)]
        self.err.write(f"{_CLEAR}{self.accent(mark)} {self.dim(line)}")
        self.err.flush()
        self._drawn = True

    def _hide_status(self) -> None:
        if self._drawn:
            self.err.write(_CLEAR)
            self.err.flush()
            self._drawn = False

    # -------------------------------------------------------------------- diffs

    def diff(self, text: str) -> list[str]:
        """The lines of a change, with the marks of additions and removals in colour."""
        lines = []
        in_change = False
        for raw in text.splitlines():
            line = plain(raw, strict=True)
            if line.startswith("@@"):
                in_change = True
                lines.append(self.accent(line))
            elif not in_change and line.startswith(("---", "+++", "diff --git", "index ")):
                continue
            elif line.startswith("+"):
                lines.append(self.good(line))
            elif line.startswith("-"):
                lines.append(self.bad(line))
            else:
                lines.append(line)
        return lines

    def file_line(self, path: str, diff: str, note: str = "") -> str:
        counts = self.counts(*lines_changed(diff))
        rest = "  ".join(part for part in (counts, self.dim(note)) if part)
        return f"{self.bold(plain(path, strict=True))}  {rest}".rstrip()


def on_interrupt(loop: asyncio.AbstractEventLoop, act: Callable[[], None]) -> Callable[[], None]:
    """Calls `act` for every Ctrl-C, until what this returns is called."""
    if not platform.IS_WINDOWS:
        loop.add_signal_handler(signal.SIGINT, act)
        return lambda: loop.remove_signal_handler(signal.SIGINT) and None
    before = signal.signal(signal.SIGINT, lambda *_: loop.call_soon_threadsafe(act))
    return lambda: signal.signal(signal.SIGINT, before) and None


class Keyboard:
    """The keys of the person in front of the terminal, also when something else is piped in."""

    def __init__(self, handle: int) -> None:
        self._handle = handle

    @classmethod
    def find(cls) -> Self | None:
        if platform.IS_WINDOWS:
            from .console import ConsoleKeyboard

            return ConsoleKeyboard.find()  # type: ignore[return-value]
        # Confirm only on a foreground terminal. An inherited terminal can still
        # report its foreground group when the device file cannot.
        for inherited in (False, True):
            if inherited and not os.isatty(0):
                break
            try:
                handle = os.dup(0) if inherited else os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY | os.O_CLOEXEC)
            except OSError:
                continue
            try:
                if os.tcgetpgrp(handle) == os.getpgrp():
                    return cls(handle)
            except OSError:
                os.close(handle)
                continue
            os.close(handle)
            break
        return None

    def close(self) -> None:
        os.close(self._handle)

    async def _read(self, take: Callable[[bytes], str | None]) -> str:
        """Waits in a thread, since macOS cannot watch /dev/tty in any other way than this."""
        awake, wake = os.pipe()

        def wait() -> str:
            while True:
                ready, _, _ = select.select([self._handle, awake], [], [])
                if awake in ready:
                    return ""
                data = os.read(self._handle, 65536)
                if not data:
                    raise EOFError
                if (found := take(data)) is not None:
                    return found

        waiting = asyncio.get_running_loop().run_in_executor(None, wait)
        try:
            return await asyncio.shield(waiting)
        finally:
            os.write(wake, b"x")
            with contextlib.suppress(OSError, EOFError):
                await waiting
            os.close(awake)
            os.close(wake)

    async def key(self, allowed: str, *, wait: float = 0.6) -> str:
        """One of the keys in `allowed`. What was typed before the question came up, or in the
        first moment after, does not count: it was not meant for it."""
        before = termios.tcgetattr(self._handle)
        shown_at = time.monotonic()

        def take(data: bytes) -> str | None:
            if time.monotonic() - shown_at < wait or len(data) != 1:
                return None  # Too early, or something pasted.
            pressed = data.decode("ascii", "ignore").lower()
            return pressed if pressed and pressed in allowed else None

        try:
            # At once: waiting for the output to be read first can take for ever.
            tty.setcbreak(self._handle, termios.TCSANOW)
            termios.tcflush(self._handle, termios.TCIFLUSH)
            return await self._read(take)
        finally:
            termios.tcsetattr(self._handle, termios.TCSANOW, before)
            # macOS sets PENDIN on returning to canonical mode.
            if before[3] & termios.ICANON and not before[3] & getattr(termios, "PENDIN", 0):
                termios.tcflush(self._handle, termios.TCIFLUSH)

    async def line(self, *, or_empty: bool = False) -> str:
        """A line, ended with return."""
        termios.tcflush(self._handle, termios.TCIFLUSH)

        def take(data: bytes) -> str | None:
            text = data.decode("utf-8", "replace").strip()
            return text if text or or_empty else None

        return await self._read(take)
