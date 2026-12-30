"""`hyg` in the console of Windows: keys, lines, secrets, the live terminal, and the way to the app."""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from support.shell import IS_WINDOWS, ConsoleTerminal, needed

from hypergravity_server import config
from hypergravity_server.hyg import console, in_sight, mac, words

pytestmark = pytest.mark.skipif(not IS_WINDOWS, reason="Only Windows has this console")

SERVER_DIR = Path(__file__).resolve().parents[1]

_BEFORE = """\
import asyncio, base64, ctypes, json, sys
from hypergravity_server.hyg import console
from hypergravity_server.hyg.screen import Keyboard, Screen

def modes():
    kernel, found = ctypes.windll.kernel32, []
    for name in ("CONIN$", "CONOUT$"):
        mode = ctypes.c_uint()
        handle = ctypes.c_void_p(kernel.CreateFileW(name, ctypes.c_uint(0xC0000000), 3, None, 3, 0, None))
        assert kernel.GetConsoleMode(handle, ctypes.byref(mode))
        found.append(mode.value)
    return found

def told(*what):
    print(*what, flush=True)

at_first = modes()
"""


def in_console(tmp_path: Path, script: str, *, somebody: bool = True) -> ConsoleTerminal:
    program = tmp_path / "program.py"
    program.write_text(_BEFORE + script, encoding="utf-8")
    env = {**needed(tmp_path), "PYTHONPATH": str(SERVER_DIR), "PATH": os.environ["PATH"]}
    return ConsoleTerminal([sys.executable, str(program)], env, tmp_path, somebody=somebody)


_LEFT, _UP, _RIGHT, _DOWN, _DELETE = 0x25, 0x26, 0x27, 0x28, 0x2E


@pytest.mark.parametrize(
    ("typed", "text", "at"),
    [
        (["unsent", "\x01", _UP, _DOWN], "unsent", 6),  # What was never sent comes back.
        ([_UP, _UP], "first", 5),
        ([_UP, _UP, _UP, _DOWN, _DOWN, _DOWN], "", 0),
        ([_UP, "!", _UP, _DOWN], "second!", 7),
        (["ac", _LEFT, "b"], "abc", 2),
        (["abc", "\x01", _DELETE, "\x04"], "c", 0),
        (["one two", "\x17"], "one ", 4),
        (["one two", "\x7f", "\x7f"], "", 0),
        (["one two", (_LEFT, True), "\x0b"], "one ", 4),
        (["one two", (_LEFT, True), "\x15"], "two", 0),
        (["one two", "\x01", (_RIGHT, True)], "one two", 3),
        (["ab", "\x08", "\x08", "\x08", "c"], "c", 1),
        (["gone", "\x1b", "a\tb"], "a\tb", 3),
        (["\ud83d", "\ude00", "ü"], "\U0001f600ü", 2),
    ],
)
def test_keys_of_a_line(typed: list[Any], text: str, at: int) -> None:
    line = console.Line(["first", "second"])
    for part in typed:
        if isinstance(part, str):
            assert not any([line.press(letter) for letter in part])
        else:
            key, ctrl = part if isinstance(part, tuple) else (part, False)
            assert not line.press("", key, ctrl)
    assert (line.text, line.at) == (text, at)
    assert line.press("\r")


def test_a_line_can_be_left() -> None:
    line = console.Line([])
    for letter in "\x04\x1a":
        with pytest.raises(EOFError):
            line.press(letter)
    line.press("a")
    assert not line.press("\x1a") and line.text == "a"
    with pytest.raises(KeyboardInterrupt):
        line.press("\x03")


class _Screen:
    """What a console makes of the few codes that a line is drawn with."""

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self.rows, self.row, self.column = [""] * height, 0, 0

    def write(self, text: str) -> None:
        for code, letter in re.findall(r"\x1b\[(\d*[A-Z])|([^\x1b])", text):
            if letter == "\r":
                self.column = 0
            elif letter == "\n" and self.row == self.height - 1:
                self.rows = [*self.rows[1:], ""]
            elif letter == "\n":
                self.row += 1
            elif letter:
                assert self.column < self.width, "Written past the edge"
                self.rows[self.row] = self.rows[self.row][: self.column].ljust(self.column) + letter
                self.column += 1
            elif code == "J":
                self.rows[self.row :] = [self.rows[self.row][: self.column], *[""] * (self.height - self.row - 1)]
            elif code.endswith("A"):
                self.row = max(0, self.row - int(code[:-1]))
            else:
                self.column += int(code[:-1])


@pytest.mark.parametrize("seed", range(40))
def test_a_line_on_the_screen(seed: int) -> None:
    """However a line is typed and changed, it stands there once, and the next letter goes where it belongs."""
    chance = random.Random(seed)
    width, height = chance.randint(5, 12), chance.randint(2, 5)
    line, shown, screen = console.Line(["short", "a message with\ntwo lines", "m" * 40]), console.Shown("> "), _Screen(width, height)
    screen.write(shown.draw("", 0, width, height))
    for _ in range(80):
        what = chance.choice(["x", "word ", "\x08", "\x01", "\x05", "\x17", _LEFT, _LEFT, _RIGHT, _UP, _DOWN, _DELETE])
        for press in what if isinstance(what, str) else [what]:
            line.press(press) if isinstance(press, str) else line.press("", press)
        screen.write(shown.draw(line.text, line.at, width, height))
        rows = [row[at : at + width] for row in f"> {line.text}".split("\n") for at in range(0, len(row) + 1, width)]
        to_here = [row[at : at + width] for row in f"> {line.text[: line.at]}".split("\n") for at in range(0, len(row) + 1, width)]
        assert screen.rows[screen.row][: screen.column].ljust(screen.column) == to_here[-1]
        here = len(to_here) - 1
        first = here - screen.row
        for place, row in enumerate(screen.rows):
            if 0 <= first + place < len(rows) and (len(rows) <= height or place <= screen.row):
                assert row.rstrip() == rows[first + place].rstrip(), (line.text, screen.rows)


def test_edits_and_history_in_a_real_console(tmp_path: Path) -> None:
    there = in_console(tmp_path, """
console.add_history("sent before")
for _ in range(4):
    told("GOT", ascii(console.typed("> ")))
told(modes() == at_first)
console.clear_history()
try:
    console.typed("> ")
except KeyboardInterrupt:
    told("STOPPED")
""")
    there.sees("> ")
    there.type("unsent\x01\x1b[A\x1b[B!\n")
    there.sees("GOT 'unsent!'")
    there.type("\x1b[A\x1b[D\x1b[D_\n")
    there.sees("GOT 'sent befo_re'")
    there.type("first\nsecond\n")
    there.sees("GOT 'first'")
    there.sees("GOT 'second'")
    there.sees("True")
    there.sees("> ")
    there.type("\x1b[Ano\x03")
    there.sees("no")
    there.sees("STOPPED")
    assert there.ends() == 0


_WHO_IS_THERE = """
def nobody_types():
    try:
        console.typed("")
    except EOFError:
        return not console.has_line(0)

print("NOBODY" if Keyboard.find() is None and nobody_types() and asyncio.run(console.secret(lambda: None, 10)) is None else "SOMEBODY")
"""


def test_a_console_that_an_agent_has_made_is_nobodys(tmp_path: Path) -> None:
    there = in_console(tmp_path, _WHO_IS_THERE, somebody=False)
    there.sees("NOBODY")
    assert there.ends() == 0


@pytest.mark.parametrize("how", [subprocess.CREATE_NO_WINDOW, subprocess.CREATE_NEW_CONSOLE] if IS_WINDOWS else [])
def test_a_console_without_a_window_in_sight_is_nobodys(tmp_path: Path, how: int) -> None:
    hidden = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=subprocess.SW_HIDE)
    env = {**needed(tmp_path), "PYTHONPATH": str(SERVER_DIR), "PATH": os.environ["PATH"]}
    done = subprocess.run(
        [sys.executable, "-c", _BEFORE + _WHO_IS_THERE], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
        creationflags=how, startupinfo=hidden,
    )
    assert done.stdout.strip() == "NOBODY", done.stderr


class _Told:
    """What Windows would say. The numbers are those that it says for a console in Windows Terminal."""

    def __init__(
        self, kind: str, *, owner: int = 1, open_: tuple[int, ...] = (), makers: tuple[str, ...] = (), desktop: bool = True
    ) -> None:
        self._kind, self._owner, self._open, self._makers, self._desktop = kind, owner, open_, makers, desktop

    def console(self) -> int | None:
        return 1 if self._kind else None

    def is_on_the_desktop(self) -> bool:
        return self._desktop

    def kind(self, window: int) -> str:
        return self._kind

    def owner(self, window: int) -> int:
        return self._owner

    def is_open(self, window: int) -> bool:
        return window in self._open

    def pid(self, window: int) -> int:
        return window

    def program(self, pid: int) -> str:
        return {2: "windowsterminal.exe", 3: "agent.exe"}[pid]

    def makers(self) -> list[tuple[int, str]]:
        return list(enumerate(self._makers, start=10))

    def with_open_windows(self) -> set[int]:
        return set(self._open)


_OWN, _LENT = "ConsoleWindowClass", "PseudoConsoleWindow"


@pytest.mark.parametrize(("told", "is_a_persons"), [
    (_Told(_OWN, open_=(1,)), True),
    (_Told(_OWN), False),  # Hidden or put away.
    (_Told(_OWN, open_=(1,), desktop=False), False),  # Of a service, or on a desktop that is never shown.
    (_Told(""), False),
    (_Told("Another", open_=(1,)), False),
    (_Told(_LENT, open_=(1, 2), owner=2), True),  # Windows Terminal.
    (_Told(_LENT, open_=(1,), owner=2, makers=("windowsterminal.exe",)), False),
    (_Told(_LENT, open_=(1, 3), owner=3), False),
    # Such a console can say of itself that it is shown.
    (_Told(_LENT, open_=(1,)), False),
    # In an editor, one part of it makes the console and another has the window.
    (_Told(_LENT, open_=(11,), makers=("code.exe", "code.exe", "explorer.exe")), True),
    (_Told(_LENT, open_=(12,), makers=("code.exe", "code.exe", "explorer.exe")), False),
    # An agent that somebody has started in a terminal opens one for itself.
    (_Told(_LENT, open_=(12,), makers=("codex.exe", "pwsh.exe", "windowsterminal.exe")), False),
    (_Told(_LENT, open_=(11,), makers=("node.exe", "code.exe")), False),
])  # fmt: skip
def test_who_sees_a_console(monkeypatch: pytest.MonkeyPatch, told: _Told, is_a_persons: bool) -> None:
    monkeypatch.setattr(in_sight, "_System", lambda: told)
    assert in_sight._is_a_persons() is is_a_persons


def test_keys_lines_and_secrets_leave_the_console_as_it_was(tmp_path: Path) -> None:
    there = in_console(tmp_path, """
screen, keys = Screen(), Keyboard.find()

async def ask():
    screen.say("Sure?")
    told("KEY", ascii(await keys.key("yn")))
    screen.say("Name:")
    told("LINE", ascii(await keys.line()))
    try:
        await asyncio.wait_for(keys.line(), 0.3)
    except TimeoutError:
        told("GIVEN UP")
    told("SECRET", ascii(await console.secret(lambda: screen.say("Secret:"), 1000)))
    screen.say("Again:")
    try:
        await keys.line()
    except EOFError:
        told("NOTHING")

asyncio.run(ask())
told("SAME", modes() == at_first)
""")
    there.sees("Sure?")
    there.type("n")  # Too early to be an answer.
    there.press("y")
    there.sees("KEY 'y'")
    there.sees("Name:")
    there.look(0.2)
    there.type("Zoë 日本x\x7f\U0001f600\n")
    there.sees(f"LINE {ascii('Zoë 日本\U0001f600')}")
    there.sees("GIVEN UP")
    there.sees("Secret:")
    there.look(0.2)
    there.type("not shown\x7f\nsecond line\n")
    there.sees("SECRET")
    assert "not show" not in there.text.split("SECRET")[0] and "second" not in there.text.split("SECRET")[0]
    there.sees(ascii(b"not show\nsecond line\n"))
    there.sees("Again:")
    there.look(0.2)
    there.type("\x04")
    there.sees("NOTHING")
    there.sees("SAME True")
    assert there.ends() == 0


def test_a_message_is_edited_pasted_and_given_up(tmp_path: Path) -> None:
    there = in_console(tmp_path, """
from hypergravity_server.hyg.__main__ import _one_message
while True:
    try:
        told("MESSAGE", ascii(_one_message()))
    except KeyboardInterrupt:
        told("STOPPED")
    except EOFError:
        break
told("SAME", modes() == at_first)
""")
    there.look(1)
    there.type("hello wörld\n")
    there.sees(f"MESSAGE {ascii('hello wörld')}")
    there.look(0.4)
    there.type("one\ntwo\nthree")
    there.sees("three")  # A return that comes with the paste belongs to it.
    there.type("\n")
    there.sees(r"MESSAGE 'one\ntwo\nthree'")
    there.look(0.4)
    there.type("\x03")
    there.sees("STOPPED")
    there.look(0.4)
    there.type("\x04")
    there.sees("SAME True")
    assert there.ends() == 0


def test_live_terminal_gets_every_key_and_ends_with_its_program(tmp_path: Path) -> None:
    there = in_console(tmp_path, """
from types import SimpleNamespace
from hypergravity_server.hyg import terminal

class Socket:
    def __init__(self):
        self.typed, self.kinds, self.ended = "", [], asyncio.Event()

    async def send(self, frame):
        frame = json.loads(frame)
        self.kinds.append(frame["type"])
        if frame["type"] == "input":
            self.typed += base64.b64decode(frame["data"]).decode()
            if self.typed.endswith("q"):
                self.ended.set()

    def __aiter__(self):
        return self._all()

    async def _all(self):
        yield json.dumps({"type": "output", "data": base64.b64encode(b"READY\\r\\n").decode()})
        await self.ended.wait()
        yield json.dumps({"type": "exit", "code": 7})

socket = Socket()
code = asyncio.run(terminal._attach_live(SimpleNamespace(screen=Screen()), socket, cols=80, rows=24))
told("TYPED", ascii(socket.typed), "FIRST", socket.kinds[0], "CODE", code)
told("SAME", modes() == at_first)
""")
    there.sees("READY")
    there.look(0.3)
    there.type("a\x03\x1b[Aé")
    there.look(0.3)
    there.type("q")
    there.sees("TYPED")
    there.sees(ascii("a\x03\x1b[Aéq")[1:-1])
    there.sees("FIRST resize CODE 7")
    there.sees("SAME True")
    assert there.ends() == 0


def test_nul_is_nobody_and_pipes_are_utf8(tmp_path: Path) -> None:
    program = "import sys; from hypergravity_server.hyg import console; console.prepare(); print(sys.stdin.isatty(), ascii(sys.stdin.read()), '…')"
    env = {**needed(tmp_path), "PYTHONPATH": str(SERVER_DIR), "PATH": os.environ["PATH"]}
    nobody = subprocess.run([sys.executable, "-c", program], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=True)
    assert nobody.stdout.decode() == "False '' …\n"
    given = subprocess.run([sys.executable, "-c", program], env=env, input="wörld".encode(), capture_output=True, timeout=20, check=True)
    assert given.stdout.decode() == f"False {ascii('wörld')} …\n"


async def test_settings_that_only_this_person_can_open_are_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = tmp_path / "config.json"
    monkeypatch.setenv("HYPERGRAVITY_CONFIG", str(settings))
    monkeypatch.setenv("HYPERGRAVITY_DB", str(tmp_path / "helper.db"))
    monkeypatch.delenv("HYPERGRAVITY_CONFIG_PLAINTEXT", raising=False)
    assert await mac.Mac._look() is None  # The app has never run.

    made = config.load_or_create_config()
    assert made.token not in settings.read_text(encoding="utf-8")
    assert config.read_saved_config(settings)["token"] == made.token

    settings.write_text("{", encoding="utf-8")
    with pytest.raises(mac.HygProblem, match="is damaged"):
        await mac.Mac._look()


def test_opens_the_installed_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LOCALAPPDATA", "PROGRAMFILES"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv(mac.APP_VARIABLE, raising=False)
    monkeypatch.delenv(mac.OPEN_VARIABLE, raising=False)
    started: list[tuple[list[str], dict[str, Any]]] = []
    monkeypatch.setattr(mac.subprocess, "Popen", lambda argv, **more: started.append((argv, more)))
    with pytest.raises(mac.HygProblem, match="isn’t installed"):
        mac.open_app()

    app = tmp_path / "LOCALAPPDATA" / "Hypergravity" / "hypergravity-windows.exe"
    app.parent.mkdir(parents=True)
    app.write_bytes(b"")
    mac.open_app(in_background=True)
    mac.open_app()
    assert [argv for argv, _ in started] == [[str(app), "--login"], [str(app)]]
    assert all(more["creationflags"] & subprocess.DETACHED_PROCESS for _, more in started)


def test_short_paths_read_as_everywhere(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert words.short_path(str(tmp_path)) == "~"
    assert words.short_path(str(tmp_path / "Developer" / "harbor")) == "~/Developer/harbor"
    assert words.short_path(str(tmp_path) + "-other") == str(tmp_path) + "-other"
