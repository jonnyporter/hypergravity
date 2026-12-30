"""What a program needs around it to start, and a terminal of its own to run it in, on every system."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

IS_WINDOWS = sys.platform == "win32"
_CODES = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[=>()78][0B]?")
_AHEAD = re.compile(r"\x1b\[(\d*)C")
_TO_LINE = re.compile(r"\x1b\[\d*(?:;\d*)?H")


# How a test starts the helper that `hyg` talks to, as the app does it.
HELPER = [sys.executable, "-m", "hypergravity_server.cli", "--app-owned", "--no-lms-autostart"]
if IS_WINDOWS:
    # On a Mac `SHELL` keeps the programs of the person away from it. Here their PATH is in the registry, whatever the home is.
    _ON_ITS_OWN = """
import runpy
from hypergravity_server import starting
starting.path_in_registry = lambda: ""
runpy.run_module("hypergravity_server.cli", run_name="__main__", alter_sys=True)
"""
    HELPER[1:3] = ["-c", _ON_ITS_OWN]


def path_with(*folders: str | Path) -> str:
    """Where the programs of a test are looked for: in these folders, beside Git, and where the system has its own."""
    git = shutil.which("git")
    own = [str(folder) for folder in folders]
    if not IS_WINDOWS:
        return ":".join([*own, str(Path(git or "/usr/bin/git").parent), "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    root = os.environ["SYSTEMROOT"]
    return ";".join([*own, *([str(Path(git).parent)] if git else []), rf"{root}\System32", root])


def needed(home: Path) -> dict[str, str]:
    """Without these no program starts on Windows. Other systems need nothing.

    There the helper also looks for models and engines in a folder outside of the home. A test must never find the real ones."""
    if not IS_WINDOWS:
        return {}
    given = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMDATA", "PROGRAMFILES", "NUMBER_OF_PROCESSORS")
    local = home / "AppData" / "Local"
    for folder in (local / "Temp", home / "AppData" / "Roaming"):
        folder.mkdir(parents=True, exist_ok=True)
    return {
        **{name: os.environ[name] for name in given if name in os.environ},
        "USERPROFILE": str(home), "LOCALAPPDATA": str(local), "APPDATA": str(home / "AppData" / "Roaming"),
        "TEMP": str(local / "Temp"), "TMP": str(local / "Temp"), "USERNAME": "Sam",
        "HYPERGRAVITY_RUNTIME": str(home / "no-runtime"), "HYPERGRAVITY_ENGINES": str(home / "no-engines"),
    }  # fmt: skip


def python_itself() -> tuple[str, dict[str, str]]:
    """The Python of these tests, and what it has to be told. On Windows the one of a virtual environment only starts another,
    so whoever starts it is not the one that has started what runs."""
    if not IS_WINDOWS:
        return sys.executable, {}
    return sys._base_executable, {"__PYVENV_LAUNCHER__": sys.executable}  # type: ignore[attr-defined]


def _hear_ctrl_c() -> None:
    """Whoever started the tests may have turned it off, and all that they start would not hear it either."""
    import ctypes

    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)


def interruptible() -> dict[str, Any]:
    """How `Popen` starts a program that can get a Ctrl-C of its own from `press_ctrl_c`."""
    if not IS_WINDOWS:
        return {"preexec_fn": lambda: signal.signal(signal.SIGINT, signal.SIG_DFL)}
    _hear_ctrl_c()
    return {"creationflags": subprocess.CREATE_NO_WINDOW}


def press_ctrl_c(program: subprocess.Popen[Any]) -> None:
    if not IS_WINDOWS:
        program.send_signal(signal.SIGINT)
        return
    press = (
        "import ctypes, sys; k = ctypes.windll.kernel32; k.FreeConsole(); assert k.AttachConsole(int(sys.argv[1])); "
        "k.SetConsoleCtrlHandler(None, True); assert k.GenerateConsoleCtrlEvent(0, 0); k.Sleep(100)"
    )
    subprocess.run([sys.executable, "-c", press, str(program.pid)], check=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)


# Nobody sees a console that a program has made for itself, and `hyg` knows that. In these the test plays the person.
_SOMEBODY = """
import runpy, sys
from hypergravity_server.hyg import in_sight
in_sight.is_a_persons = lambda: True
sys.argv = sys.argv[1:]
if sys.argv[0] == "-m":
    sys.argv = sys.argv[1:]
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
elif sys.argv[0] == "-c":
    program = sys.argv.pop(1)
    exec(compile(program, "<string>", "exec"))
else:
    runpy.run_path(sys.argv[0], run_name="__main__")
"""


def with_somebody(argv: list[str]) -> list[str]:
    """For a Python program that starts in a console of the tests."""
    return [argv[0], "-c", _SOMEBODY, *argv[1:]] if IS_WINDOWS else argv


# Every program takes longer to start here, and much longer beside other work. What never comes is still missed.
_PATIENCE = 8


class ConsoleTerminal:
    """A console of Windows with somebody at the keyboard, as `Terminal` in `test_hyg.py` is one of macOS."""

    def __init__(self, argv: list[str], env: dict[str, str], folder: Path, *, somebody: bool = True) -> None:
        import winpty

        if somebody and argv[0] == sys.executable:
            argv = with_somebody(argv)

        _hear_ctrl_c()
        self._console: Any = winpty.PTY(300, 60, backend=winpty.enums.Backend.ConPTY)
        block = "\0".join(f"{name}={value}" for name, value in sorted(env.items())) + "\0"
        self._console.spawn(argv[0], cmdline=subprocess.list2cmdline(argv[1:]), cwd=str(folder), env=block)
        self.pid = int(self._console.pid)
        self.raw = ""
        self.seen = 0

    @property
    def text(self) -> str:
        """What a person reads. The console moves on over spaces, and says where a line begins."""
        spaced = _AHEAD.sub(lambda far: " " * int(far[1] or 1), self.raw)
        return _CODES.sub("", _TO_LINE.sub("\n", spaced)).replace("\r\n", "\n")

    def _read(self, wait: float) -> bool:
        end = time.monotonic() + wait
        while True:
            try:
                came = self._console.read(blocking=False)
            except Exception:
                return False
            if came:
                self.raw += came
                return True
            if not self._console.isalive():
                return False
            if time.monotonic() >= end:
                return True
            time.sleep(0.01)

    def sees(self, words: str, seconds: float = 15) -> str:
        """Waits for words that came after the last ones it waited for."""
        end = time.monotonic() + seconds * _PATIENCE
        while words not in self.text[self.seen :]:
            if time.monotonic() > end or not self._read(0.1):
                if words in self.text[self.seen :]:
                    break
                raise AssertionError(f"{words!r} did not come up in:\n{self.text[self.seen :]}")
        self.seen = self.text.index(words, self.seen) + len(words)
        return self.text

    def look(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0 and self._read(left):
            pass

    def press(self, key: str) -> None:
        self.look(0.75)  # A key in the first moment does not count.
        self.type(key)

    def type(self, text: str) -> None:
        self._console.write(text.replace("\n", "\r"))

    def ends(self, seconds: float = 15) -> int:
        end = time.monotonic() + seconds * _PATIENCE
        while time.monotonic() < end and self._read(0.05):
            pass
        while time.monotonic() < end + 5:
            if not self._console.isalive():
                return int(self._console.get_exitstatus())
            time.sleep(0.05)
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.pid)], capture_output=True, check=False)
        raise AssertionError(f"Still running:\n{self.text}")
