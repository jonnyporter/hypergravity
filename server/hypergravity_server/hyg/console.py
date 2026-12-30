"""The console of Windows. It has no terminal file and no terminal settings, so `hyg` reads its keys in another way there.

Nothing in here is used on other systems.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import ctypes
import io
import os
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from typing import Any, Self

from . import in_sight
from .screen import Keyboard

_INPUT, _WINDOW = 1, 4
_PROCESSED, _LINE, _ECHO, _RESIZES, _SEQUENCES = 0x1, 0x2, 0x4, 0x8, 0x200
_SHOWS_COLORS = 0x1 | 0x4
_ALT = 0x12
_STOPPED = 995
_CTRL = 0x4 | 0x8
_END_KEYS = "\x04\x1a"  # Ctrl-D as everywhere, and Ctrl-Z as people on Windows know it.
# The keys of a line that is edited, as readline has them on a Mac.
_BY_LETTER = {
    "\r": "done", "\n": "done", "\x01": "home", "\x02": "left", "\x04": "delete", "\x05": "end", "\x06": "right", "\x08": "back",
    "\x0b": "cut the rest", "\x0e": "down", "\x10": "up", "\x15": "cut", "\x17": "word back", "\x1b": "clear", "\x7f": "word back",
}  # fmt: skip
_BY_KEY = {0x23: "end", 0x24: "home", 0x25: "left", 0x26: "up", 0x27: "right", 0x28: "down", 0x2E: "delete"}
_PASTE_WAIT = 0.05


class _Event(ctypes.Structure):
    _fields_ = [
        ("kind", ctypes.c_ushort), ("is_down", ctypes.c_int), ("times", ctypes.c_ushort), ("key", ctypes.c_ushort),
        ("scan", ctypes.c_ushort), ("letter", ctypes.c_ushort), ("held", ctypes.c_uint),
    ]  # fmt: skip


class _ReadControl(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("given", ctypes.c_uint), ("ends_at", ctypes.c_uint), ("held", ctypes.c_uint)]


def _windows() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    handle, number, pointer = ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p
    kernel.CreateFileW.argtypes = (ctypes.c_wchar_p, number, number, pointer, number, number, handle)
    kernel.CreateFileW.restype = handle
    kernel.CreateEventW.argtypes = (pointer, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CreateEventW.restype = handle
    kernel.SetEvent.argtypes = kernel.ResetEvent.argtypes = kernel.CloseHandle.argtypes = (handle,)
    kernel.FlushConsoleInputBuffer.argtypes = (handle,)
    kernel.GetNumberOfConsoleInputEvents.argtypes = (handle, ctypes.POINTER(number))
    kernel.GetConsoleMode.argtypes = (handle, ctypes.POINTER(number))
    kernel.SetConsoleMode.argtypes = (handle, number)
    kernel.WaitForMultipleObjects.argtypes = (number, ctypes.POINTER(handle), ctypes.c_int, number)
    kernel.ReadConsoleInputW.argtypes = kernel.PeekConsoleInputW.argtypes = (handle, pointer, number, ctypes.POINTER(number))
    kernel.ReadConsoleW.argtypes = (handle, pointer, number, ctypes.POINTER(number), pointer)
    return kernel


_kernel = _windows() if sys.platform == "win32" else None


def _mode_of(handle: int | None) -> int | None:
    """How a console is set, and nothing for what is no console."""
    mode = ctypes.c_uint()
    return mode.value if handle and _kernel.GetConsoleMode(handle, ctypes.byref(mode)) else None


# --- The three streams ------------------------------------------------------------------------


class _Nowhere(io.FileIO):
    """`NUL`, which Python takes for a terminal on Windows."""

    def isatty(self) -> bool:
        return False


def prepare() -> None:
    """Colors in every console, UTF-8 in every pipe and file, and nobody at the keyboard where the input is `NUL`."""
    import msvcrt

    for name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            continue
        handle = msvcrt.get_osfhandle(stream.fileno())  # type: ignore[attr-defined]
        mode = _mode_of(handle)
        if mode is None:
            if stream.isatty():
                raw = _Nowhere(stream.fileno(), "rb" if name == "stdin" else "wb", closefd=False)
                buffer = io.BufferedReader(raw) if name == "stdin" else io.BufferedWriter(raw)
                setattr(sys, name, io.TextIOWrapper(buffer, encoding="utf-8"))
            elif name == "stdin":
                stream.reconfigure(encoding="utf-8", errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
        elif name != "stdin" and mode & _SHOWS_COLORS != _SHOWS_COLORS:
            if _kernel.SetConsoleMode(handle, mode | _SHOWS_COLORS):
                atexit.register(_kernel.SetConsoleMode, handle, mode)
            else:
                os.environ["TERM"] = "dumb"


# --- Keys -------------------------------------------------------------------------------------


class Keys:
    """What is typed at the console, also when something else is piped in."""

    def __init__(self, handle: int) -> None:
        self._handle = handle
        self._wake = _kernel.CreateEventW(None, True, False, None)
        self._half = ""
        self.on_resize: Callable[[], None] | None = None

    @classmethod
    def open(cls) -> Self | None:
        """Nothing where there is no console, or one that no person sees."""
        if not in_sight.is_a_persons():
            return None
        handle = _kernel.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None)
        if handle in (None, ctypes.c_void_p(-1).value):
            return None
        if _mode_of(handle) is None:
            _kernel.CloseHandle(handle)
            return None
        return cls(handle)

    def close(self) -> None:
        _kernel.CloseHandle(self._wake)
        _kernel.CloseHandle(self._handle)

    @contextlib.contextmanager
    def one_by_one(self, *, everything: bool = False) -> Iterator[None]:
        """Keys come at once and are not shown. With `everything`, also Ctrl-C and arrows, as a program in a terminal gets them."""
        before = _mode_of(self._handle)
        if before is None:
            raise EOFError
        mode = before & ~(_LINE | _ECHO)
        if everything:
            mode = mode & ~_PROCESSED | _RESIZES | _SEQUENCES
        _kernel.SetConsoleMode(self._handle, mode)
        try:
            yield
        finally:
            _kernel.SetConsoleMode(self._handle, before)

    def forget(self) -> None:
        """What was typed until now does not count."""
        self._half = ""
        _kernel.FlushConsoleInputBuffer(self._handle)

    def stop(self) -> None:
        """Ends the `read` that waits in another thread."""
        _kernel.SetEvent(self._wake)

    def read(self, patience: float | None = None) -> str | None:
        """What was typed. Empty after `stop`, and nothing where nobody typed for so long."""
        until = None if patience is None else time.monotonic() + patience
        both = (ctypes.c_void_p * 2)(self._wake, self._handle)
        while True:
            left = 0xFFFFFFFF if until is None else max(0, int((until - time.monotonic()) * 1000))
            came = _kernel.WaitForMultipleObjects(2, both, False, left)
            if came == 0:
                _kernel.ResetEvent(self._wake)
                return ""
            if came != 1:
                return None if came == 0x102 else ""
            if typed := self._letters():
                return typed

    def _letters(self) -> str:
        events, count = (_Event * 512)(), ctypes.c_uint()
        if not _kernel.ReadConsoleInputW(self._handle, events, len(events), ctypes.byref(count)):
            raise EOFError
        typed = self._half
        for event in events[: count.value]:
            if event.kind == _WINDOW and self.on_resize:
                self.on_resize()
            # A letter that was entered by its number comes as Alt is let go.
            elif event.kind == _INPUT and event.letter and (event.is_down or event.key == _ALT):
                typed += chr(event.letter) * max(1, event.times)
        # Signs beyond the first 65,536 come as two.
        self._half = typed[-1] if typed and "\ud800" <= typed[-1] < "\udc00" else ""
        return typed.removesuffix(self._half).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")

    def has_line(self, patience: float) -> bool:
        """Whether a whole line waits already, as after a paste."""
        until = time.monotonic() + patience
        count = ctypes.c_uint()
        while True:
            events = (_Event * max(1, self._waiting()))()
            _kernel.PeekConsoleInputW(self._handle, events, len(events), ctypes.byref(count))
            if any(event.kind == _INPUT and event.is_down and event.letter == 13 for event in events[: count.value]):
                return True
            if time.monotonic() >= until:
                return False
            time.sleep(0.01)

    def _waiting(self) -> int:
        count = ctypes.c_uint()
        _kernel.GetNumberOfConsoleInputEvents(self._handle, ctypes.byref(count))
        return count.value

    def line(self, prompt: str, show: Callable[[str], None], size: Callable[[], tuple[int, int]]) -> str:
        """A line that people edit, with the messages they sent before. What comes after its return stays for the next one."""
        line, shown = Line(_history), Shown(prompt)
        before = _mode_of(self._handle)
        if before is None:
            raise EOFError
        _kernel.SetConsoleMode(self._handle, before & ~(_LINE | _ECHO | _PROCESSED | _SEQUENCES))
        try:
            show(shown.draw("", 0, *size()))
            event, count = _Event(), ctypes.c_uint()
            while True:
                if not _kernel.ReadConsoleInputW(self._handle, ctypes.byref(event), 1, ctypes.byref(count)):
                    raise EOFError
                if event.kind == _INPUT and (event.is_down or (event.key == _ALT and event.letter)):
                    for _ in range(max(1, event.times)):
                        if line.press(chr(event.letter) if event.letter else "", event.key, bool(event.held & _CTRL)):
                            show(shown.draw(line.text, len(line.text), *size()) + "\n")
                            return line.text
                # A paste is shown once and not letter by letter.
                if not self._waiting():
                    show(shown.draw(line.text, line.at, *size()))
        except KeyboardInterrupt:
            show(shown.draw(line.text, len(line.text), *size()))
            raise
        finally:
            _kernel.SetConsoleMode(self._handle, before)

    def edited_line(self) -> str:
        """A line that Windows lets people edit, for a console that knows no other way."""
        line = ""
        while True:
            room, count = ctypes.create_unicode_buffer(line, 32_768), ctypes.c_uint()
            how = _ReadControl(ctypes.sizeof(_ReadControl), len(line), 1 << 4, 0)
            ctypes.set_last_error(0)  # type: ignore[attr-defined]
            good = _kernel.ReadConsoleW(self._handle, room, 32_767, ctypes.byref(count), ctypes.byref(how))
            if ctypes.get_last_error() == _STOPPED:  # type: ignore[attr-defined]
                # Ctrl-C. Python hears of it in a moment.
                time.sleep(0.2)
                raise KeyboardInterrupt
            if not good:
                raise EOFError
            line = room[: count.value]
            if "\x04" in line:
                if line == "\x04":
                    raise EOFError
                # As in other terminals, it only counts on an empty line.
                line = line.replace("\x04", "", 1)
            elif line.endswith("\n") or not count.value:
                break
        if line[:1] == "\x1a":
            raise EOFError
        return line.rstrip("\r\n").encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


# What Up brings back. `hyg` puts in what was sent, as on a Mac. The history of Windows has every line, also the commands.
_history: list[str] = []


def add_history(text: str) -> None:
    _history.append(text)


def clear_history() -> None:
    _history.clear()


class Line:
    """What is typed, and where in it the next letter goes."""

    def __init__(self, history: list[str]) -> None:
        # The last one is what was never sent, so Down comes back to it.
        self._lines = [*history, ""]
        self._which = len(history)
        self._half = ""
        self.at = 0

    @property
    def text(self) -> str:
        return self._lines[self._which]

    def _put(self, start: int, end: int, letters: str = "") -> None:
        self._lines[self._which] = self.text[:start] + letters + self.text[end:]
        self.at = start + len(letters)

    def _word(self, step: int) -> int:
        """Where the word before (-1) or after (1) this place ends."""
        text, at = self.text, self.at
        inside = False
        while 0 <= (beside := at if step > 0 else at - 1) < len(text) and not (inside and not text[beside].isalnum()):
            inside = inside or text[beside].isalnum()
            at += step
        return at

    def press(self, letter: str, key: int = 0, ctrl: bool = False) -> bool:
        """Whether the line is done with it."""
        text, at = self.text, self.at
        if letter == "\x03":
            raise KeyboardInterrupt
        if letter and letter in _END_KEYS and not text:
            raise EOFError
        if letter == "\t" or (letter >= " " and letter != "\x7f"):
            # Signs beyond the first 65,536 come as two.
            if "\ud800" <= letter < "\udc00":
                self._half = letter
                return False
            whole = (self._half + letter).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
            self._half = ""
            self._put(at, at, whole)
            return False
        match _BY_LETTER.get(letter) if letter else _BY_KEY.get(key):
            case "done":
                return True
            case "home":
                self.at = 0
            case "end":
                self.at = len(text)
            case "left":
                self.at = self._word(-1) if ctrl and key else max(0, at - 1)
            case "right":
                self.at = self._word(1) if ctrl and key else min(len(text), at + 1)
            case "back":
                self._put(max(0, at - 1), at)
            case "word back":
                self._put(self._word(-1), at)
            case "delete":
                self._put(at, at + 1)
            case "cut":
                self._put(0, at)
            case "cut the rest":
                self._put(at, len(text))
            case "clear":
                self._put(0, len(text))
            case "up" | "down" as way:
                self._which = min(max(0, self._which + (1 if way == "down" else -1)), len(self._lines) - 1)
                self.at = len(self.text)
        return False


class Shown:
    """A line on the screen. It says what to write so that the next state of it stands there."""

    def __init__(self, prompt: str) -> None:
        self._prompt = prompt
        self._rows: list[str] = []
        self._above = 0
        self._is_at_end = True

    def draw(self, text: str, at: int, width: int, height: int) -> str:
        width, height = max(2, width), max(1, height)
        rows = _rows(self._prompt + text, width)
        before, self._rows = self._rows, rows
        was_at_end, self._is_at_end = self._is_at_end, at == len(text)
        last = len(before) - 1
        if before and was_at_end and self._is_at_end and rows[:last] == before[:last] and len(rows) > last and rows[last].startswith(before[last]):
            # Only something more at the end, which also a line longer than the window can take.
            self._above = min(len(rows), height) - 1
            return "\r\n".join([rows[last][len(before[last]) :], *rows[last + 1 :]])
        to_here = _rows(self._prompt + text[:at], width)
        here = len(to_here) - 1
        top = max(0, min(here, len(rows) - height))
        seen = rows[top : top + height]
        up = f"\x1b[{self._above}A" if self._above else ""
        self._above = here - top
        back = f"\x1b[{len(seen) - 1 - self._above}A" if len(seen) - 1 > self._above else ""
        right = f"\x1b[{_width(to_here[-1])}C" if to_here[-1] else ""
        return f"{up}\r\x1b[J" + "\r\n".join(seen) + f"{back}\r{right}"


def _rows(text: str, width: int) -> list[str]:
    """How a text lies on the screen, with room for the next letter."""
    rows, used = [""], 0
    for letter in text.replace("\t", " "):
        if letter == "\n":
            # After a full row the place before the break and the one after it are two.
            rows += ["", ""] if used >= width else [""]
            used = 0
            continue
        wide = _width(letter)
        if used + wide > width:
            rows.append("")
            used = 0
        rows[-1] += letter
        used += wide
    return [*rows, ""] if used >= width else rows


def _width(letters: str) -> int:
    return sum(0 if unicodedata.combining(one) else 2 if unicodedata.east_asian_width(one) in "WF" else 1 for one in letters)


class ConsoleKeyboard(Keyboard):
    """The keys of the person in front of the console."""

    def __init__(self, keys: Keys) -> None:
        self._keys = keys

    @classmethod
    def find(cls) -> Self | None:
        keys = Keys.open()
        return cls(keys) if keys else None

    def close(self) -> None:
        self._keys.close()

    async def _next(self, take: Callable[[str], str | None]) -> str:
        """Waits in a thread until `take` has what it wants."""

        def wait() -> str:
            while typed := self._keys.read():
                if (found := take(typed)) is not None:
                    return found
            return ""

        waiting = asyncio.get_running_loop().run_in_executor(None, wait)
        try:
            return await asyncio.shield(waiting)
        finally:
            if not waiting.done():
                self._keys.stop()
                with contextlib.suppress(OSError, EOFError):
                    await waiting

    async def key(self, allowed: str, *, wait: float = 0.6) -> str:
        shown_at = time.monotonic()

        def take(typed: str) -> str | None:
            if time.monotonic() - shown_at < wait or len(typed) != 1:
                return None  # Too early, or something pasted.
            pressed = typed.lower()
            return pressed if pressed in allowed else None

        with self._keys.one_by_one():
            self._keys.forget()
            return await self._next(take)

    async def line(self, *, or_empty: bool = False) -> str:
        """A line, ended with return. It can be given up at any moment, which Windows' own way of reading one cannot."""
        line = ""

        def show(text: str) -> None:
            sys.stderr.write(text)
            sys.stderr.flush()

        def take(typed: str) -> str | None:
            nonlocal line
            for letter in typed:
                if letter in "\r\n":
                    text, line = line.strip(), ""
                    show("\n")
                    if text or or_empty:
                        return text
                elif letter in _END_KEYS:
                    if not line:
                        raise EOFError
                elif letter in "\x08\x7f\x15\x1b":
                    rest = line[:-1] if letter in "\x08\x7f" else ""
                    gone = _width(line[len(rest) :])
                    show("\b" * gone + " " * gone + "\b" * gone)
                    line = rest
                elif letter >= " " or letter == "\t":
                    letter = " " if letter == "\t" else letter
                    line += letter
                    show(letter)
            return None

        with self._keys.one_by_one():
            self._keys.forget()
            return await self._next(take)


# --- What the commands ask for ----------------------------------------------------------------


def typed(prompt: str) -> str:
    """As `input`, which does not know Ctrl-D on Windows, and keeps there what was never sent."""
    shown = sys.stdout if sys.stdout.isatty() else sys.stderr

    def show(text: str) -> None:
        shown.write(text)
        shown.flush()

    keys = Keys.open()
    can_draw = keys is not None and shown.isatty() and os.environ.get("TERM") != "dumb"
    if not can_draw:
        show(prompt)
    if keys is None:
        raise EOFError
    try:
        return keys.line(prompt, show, lambda: os.get_terminal_size(shown.fileno())) if can_draw else keys.edited_line()
    finally:
        keys.close()


def has_line(patience: float) -> bool:
    keys = Keys.open()
    if keys is None:
        return False
    try:
        return keys.has_line(patience)
    finally:
        keys.close()


async def secret(ask: Callable[[], None], most: int) -> bytes | None:
    """A value that is never shown. A paste of several lines comes whole. Nothing where there is no console."""
    keys = Keys.open()
    if keys is None:
        return None

    def read() -> bytes:
        value = ""
        while True:
            came = keys.read(_PASTE_WAIT if "\n" in value else None)
            if not came:
                return value.encode()
            for letter in came.replace("\r\n", "\n").replace("\r", "\n"):
                if letter in _END_KEYS:
                    if not value:
                        raise EOFError
                    return value.encode()
                if letter in "\x08\x7f":
                    value = value if value.endswith("\n") else value[:-1]
                elif letter in "\x15\x1b":
                    value = value[: value.rfind("\n") + 1]
                else:
                    value += letter
            if len(value.encode()) > most:
                # The rest of it must not end up in the shell.
                while keys.read(_PASTE_WAIT):
                    pass
                return value.encode()

    try:
        with keys.one_by_one():
            keys.forget()
            ask()
            waiting = asyncio.get_running_loop().run_in_executor(None, read)
            try:
                return await asyncio.shield(waiting)
            finally:
                if not waiting.done():
                    keys.stop()
                    with contextlib.suppress(OSError, EOFError):
                        await waiting
                keys.forget()
    finally:
        keys.close()


async def piped(most: int) -> bytes:
    """All of the input, up to so many bytes. Ctrl-C does not wait for it."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[bytes] = loop.create_future()
    source = sys.stdin.fileno()

    def end(value: bytes | None, problem: BaseException | None) -> None:
        if not done.done():
            done.set_exception(problem) if problem else done.set_result(value or b"")

    def read() -> None:
        found, problem = b"", None
        try:
            # Not through `sys.stdin`: whoever waits there holds its lock, and Python fails when it ends meanwhile.
            while len(found) < most and (more := os.read(source, min(most - len(found), 65_536))):
                found += more
        except (OSError, ValueError) as exc:
            problem = OSError(str(exc))
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(end, found, problem)

    threading.Thread(target=read, daemon=True, name="reads what is piped in").start()
    return (await done).removeprefix(b"\xef\xbb\xbf")
