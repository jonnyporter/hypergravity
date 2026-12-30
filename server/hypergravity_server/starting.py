"""How the helper finds and starts the programs of others.

On Windows most of what npm installs is a batch file with the real program behind it, and a program that starts opens a
window of its own unless it is told not to.
"""

from __future__ import annotations

import errno
import os
import re
import shlex
import shutil
import signal
import stat
import struct
import subprocess
import sys
from collections.abc import Iterable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from . import platform

# What Windows says to a file that is no program, or one for another kind of computer.
_NO_PROGRAM = (193, 216)


def own_group() -> dict[str, Any]:
    """How everything is started here: as a group that can be ended whole, and on Windows without a window of its own."""
    chosen = platform.new_session_kwargs()
    if sys.platform == "win32":
        chosen["creationflags"] = chosen.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
    return chosen


def as_powershell(command: str) -> str:
    """What PowerShell is to run, with its name before it. Without that it would be read as if sh ran it, which has other
    names for the same and takes a backslash away."""
    return shlex.join(["powershell.exe", "-Command", command])


def of_powershell(command: str | None) -> str | None:
    """The other way round, however an agent writes it. `None` for all that somebody else runs."""
    if not command or not platform.IS_WINDOWS:
        return None
    try:
        first, *options, last, text = shlex.split(command)
    except ValueError:
        return None
    is_it = re.fullmatch(r"(?:.*[\\/])?(?:powershell|pwsh)(?:\.exe)?", first, re.IGNORECASE)
    plain = {"-nologo", "-noprofile", "-noninteractive", "-login"}
    return text if is_it and last.lower() in ("-command", "-c") and plain.issuperset(map(str.lower, options)) else None


# What only PowerShell and cmd understand. A backslash is one between folders for them.
_FOR_POWERSHELL = re.compile(r"\\|\$env:|\$_\b|(?:^|[;|&({]\s*)(?:[a-z]+-[a-z]+object|(?:get|set|add|clear|new|remove|move|copy|rename|stop|"
                             r"start|out|invoke|select|test|write)-[a-z]+|del|erase|rd|ri|iex|irm|iwr|copy|move|ren|type)\b", re.IGNORECASE)


def as_agent_runs_it(command: str) -> str:
    """For agents that do not say on Windows which shell they use."""
    needs = platform.IS_WINDOWS and of_powershell(command) is None and _FOR_POWERSHELL.search(command)
    return as_powershell(command) if needs else command


def remove_folder(folder: str | Path) -> None:
    """As far as that is possible. Git marks all that it keeps as only for reading, and Windows does not delete that."""

    def writable(do: Any, path: str, _exc: BaseException) -> None:
        with suppress(OSError):
            if not os.path.islink(path) and not os.path.isjunction(path):
                os.chmod(path, stat.S_IWRITE)
                do(path)

    if sys.platform == "win32":
        shutil.rmtree(folder, onexc=writable)
    else:
        shutil.rmtree(folder, ignore_errors=True)


def quietly() -> dict[str, Any]:
    """For a short command that nobody has to stop: no window of its own on Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


# What Windows starts without the help of another program. The rest of PATHEXT, such as .js, is for a script host.
_STARTS_ON_WINDOWS = (".exe", ".com", ".cmd", ".bat")
BATCH = (".cmd", ".bat")
# What `cmd.exe` would end the line at or take for a command of its own, in quotes and without them.
_NOT_FOR_BATCH = re.compile(r'[\r\n"%]|^[^ \t]*[&|<>^][^ \t]*$')


def each_once(folders: Iterable[str]) -> list[str]:
    """Every folder at its first place. Windows does not tell large and small letters apart."""
    seen: dict[str, str] = {}
    for folder in folders:
        folder = folder.strip().strip('"') if os.name == "nt" else folder
        if folder and os.path.isabs(folder):
            seen.setdefault(os.path.normcase(folder).rstrip("\\") if os.name == "nt" else folder, folder)
    return list(seen.values())


def newest_path() -> str:
    """Our own PATH, and on Windows before it what somebody has installed since."""
    ours = os.environ.get("PATH", "")
    if sys.platform != "win32":
        return ours
    return os.pathsep.join(each_once([*path_in_registry().split(os.pathsep), *ours.split(os.pathsep)]))


def path_in_registry() -> str:
    """The PATH that the next terminal of the person has, also when something was installed after this helper started."""
    if sys.platform != "win32":
        return ""
    import winreg

    found = []
    for root, place in (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ):
        try:
            with winreg.OpenKey(root, place) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
                found.append(winreg.ExpandEnvironmentStrings(value))
        except (OSError, TypeError):
            continue
    return os.pathsep.join(found)


def find_program(name: str, path: str) -> str | None:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    # Beside `claude.cmd` npm puts a `claude` for Git Bash, which Windows itself cannot start.
    exts = ("",) if os.name != "nt" or name.lower().endswith(_STARTS_ON_WINDOWS) else _STARTS_ON_WINDOWS
    names = [f"{name}{ext}" for ext in exts]
    for folder in path.split(os.pathsep):
        if not folder:
            continue
        for candidate_name in names:
            candidate = Path(folder) / candidate_name
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return str(candidate)
            except PermissionError:
                continue
    return None


def can_start(program: str) -> bool:
    """Whether this file is a program. Windows goes by the end of its name and says yes to every file otherwise."""
    is_named = os.name != "nt" or program.lower().endswith(_STARTS_ON_WINDOWS)
    return is_named and os.path.isfile(program) and os.access(program, os.X_OK)


_SETS = re.compile(r'^\s*@?SET\s+"(\w+)=([^"\r\n]*)"', re.I | re.M)
# One that sets anything else means it for the program.
_SETS_MORE = re.compile(r'^[\s@]*SET\s+(?!"?(?:dp0|_prog|PATHEXT|NODE_PATH|NODE_EXE|NP[MX]_\w+)=)', re.I | re.M)
_LONGEST_SHIM = 16_384


def _behind_shim(shim: str, path: str) -> list[str] | None:
    """What a command that npm, pnpm or yarn has put there starts: a program, or node with a script."""
    folder = os.path.dirname(os.path.abspath(shim)) + "\\"
    try:
        if os.path.getsize(shim) > _LONGEST_SHIM:
            return None
        text = Path(shim).read_text("utf-8")
    except (OSError, UnicodeError):
        return None
    line = next((line for line in reversed(text.splitlines()) if line.rstrip(" )").endswith("%*")), None)
    if line is None or _SETS_MORE.search(text):
        return None
    values = {"dp0": folder}
    for name, value in _SETS.findall(text):
        # Each of them looks for a node beside itself first, and has another value for when there is none.
        values.setdefault(name.lower(), value)
    line = line.rsplit("%*", 1)[0].rsplit(" & ", 1)[-1]
    for _ in range(3):
        line = re.sub(r"%(\w+)%", lambda found: values.get(found[1].lower(), found[0]), line.replace("%~dp0", folder))
    argv = [quoted or plain for quoted, plain in re.findall(r'"([^"]*)"|([^\s"]+)', line)]
    if not argv or any("%" in one for one in argv):
        return None
    argv = [os.path.normpath(one) if one.startswith(folder) else one for one in argv]
    if not os.path.isfile(argv[0]):
        if (found := find_program(Path(argv[0]).stem, path)) is None or found.lower().endswith(BATCH):
            return None
        argv[0] = found
    return argv if all(os.path.isfile(one) for one in argv if one.startswith(folder)) else None


def startable(argv: Sequence[str], path: str) -> list[str]:
    """What the system is given to start. On Windows a program without its folder is looked for on this PATH, not on ours.
    And a batch file is left out where possible: `cmd.exe` ends what it passes on at a line break, and takes signs such
    as & and % in it for its own."""
    program, *rest = argv
    if sys.platform != "win32":
        return [program, *rest]
    if not os.path.dirname(program):
        # Windows itself would also look in the folder that we are in, where anybody can have put one.
        if not (found := find_program(program, path)):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), program)
        program = found
    if not program.lower().endswith(BATCH):
        return [program, *rest]
    if behind := _behind_shim(program, path):
        return [*behind, *rest]
    if any(_NOT_FOR_BATCH.search(word) for word in rest):
        raise OSError(errno.EINVAL, "a batch file can’t be given these words", program)
    return [program, *rest]


def real_program(program: str, path: str = "") -> Path:
    """The file behind the name, wherever links or the batch files of npm lead."""
    if sys.platform == "win32" and program.lower().endswith(BATCH):
        if behind := _behind_shim(program, path or os.environ.get("PATH", "")):
            return Path(behind[-1]).resolve()
    return Path(program).resolve()


def system_reason(problem: OSError) -> str:
    """What the system says about it, without a dot. Windows leaves a gap there for the name of the program."""
    if getattr(problem, "winerror", None) in _NO_PROGRAM:
        return "It isn’t a program that Windows can start"
    return (problem.strerror or str(problem)).rstrip(".")


def _opens_windows(program: str) -> bool:
    """Whether Windows has it as an app with windows, not as one that works in a terminal. Its file says so."""
    try:
        with open(program, "rb") as file:
            file.seek(0x3C)
            at, = struct.unpack("<I", file.read(4))
            file.seek(at + 24 + 68)
            return struct.unpack("<H", file.read(2)) == (2,)
    except (OSError, struct.error):
        return False


def _below(pid: int, parents: dict[int, int]) -> list[int]:
    """What this one has started and what that has started. Windows keeps the number of a parent that is gone, and may
    have given it to somebody else since."""
    found, looks_at = [], [pid]
    while looks_at:
        parent = looks_at.pop()
        began = platform.process_start_time(parent) or ""
        for child, its in parents.items():
            if its == parent and child not in (0, pid, *found) and (platform.process_start_time(child) or "") >= began:
                found.append(child)
                looks_at.append(child)
    return found


def _end(pids: Iterable[int]) -> None:
    for pid in pids:
        with suppress(OSError):
            os.kill(pid, signal.SIGTERM)


def _path_of(pid: int) -> str:
    from .platform.win_callers import query_pid_image_path

    return query_pid_image_path(pid) or ""


def end_shell(pid: int) -> None:
    """Ends the shell of a terminal on Windows with all that works in it. An app that was opened from there stays, as on
    the Mac: it can have work in it that nobody has saved."""
    parents = platform.snapshot_processes()
    inside = _below(pid, parents)
    stays = {one for app in inside if _opens_windows(_path_of(app)) for one in (app, *_below(app, parents))}
    _end([pid, *(one for one in inside if one not in stays)])


def end_command(pid: int, job: Any) -> None:
    """Ends a command on Windows with all that it left running. `start` hands a file or a page to an app and is gone
    then, and that app stays."""
    parents = platform.snapshot_processes()
    inside = [one for one in parents if job.contains_pid(one)]
    opened = [one for one in inside if one != pid and parents[one] not in inside and _opens_windows(_path_of(one))]
    stays = {one for app in opened for one in (app, *_below(app, parents))}
    _end(one for one in inside if one not in stays)


def runs_under(pid: int) -> dict[int, str]:
    """What a program on Windows has running now, with the time it began. Once one in between has ended, nobody can tell
    any more whose it was."""
    return {one: began for one in _below(pid, platform.snapshot_processes()) if (began := platform.process_start_time(one))}


def end_those(running: dict[int, str]) -> None:
    _end(one for one, began in running.items() if platform.process_start_time(one) == began)


def works_in(pid: int) -> bool:
    """Whether a shell on Windows waits for something that was started in it."""
    return bool(_below(pid, platform.snapshot_processes()))
