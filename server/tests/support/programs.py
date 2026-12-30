"""Stand-ins for programs that work on every system, where a test needs a file that can be started."""

from __future__ import annotations

import io
import os
import shlex
import shutil
import sys
import time
import zipfile
from pathlib import Path


def python_program(path: Path, script: Path, *arguments: str, plays: Path | None = None) -> Path:
    """Starts `script` with these arguments before its own. Windows only starts real programs, so there it is the
    small launcher that pip makes for every command it installs. With `plays` the script takes itself for that file."""
    if sys.platform != "win32":
        words = " ".join(shlex.quote(one) for one in (sys.executable, "-I", "-S", "-B", str(script), *arguments))
        path.write_text(f'#!/bin/sh\nexec {words} "$@"\n')
        path.chmod(0o755)
        return path
    from pip._vendor import distlib

    code = (
        "import sys\n"
        "sys.dont_write_bytecode = True\n"
        f"sys.argv = [{str(plays or script)!r}, *{list(arguments)!r}, *sys.argv[1:]]\n"
        f"__file__ = {str(script)!r}\n"
        "exec(compile(open(__file__, encoding='utf-8').read(), __file__, 'exec'))\n"
    )
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("__main__.py", code)
    launcher = (Path(distlib.__file__).parent / "t64.exe").read_bytes()
    path = path.with_name(path.name if path.suffix == ".exe" else f"{path.name}.exe")
    take_away(path)
    path.write_bytes(launcher + f'#!"{sys.executable}" -I -S -X utf8\r\n'.encode() + packed.getvalue())
    return path


def script_program(path: Path, text: str) -> Path:
    """A script of Python that starts by itself. Its first line says with what, which Windows does not read."""
    if sys.platform != "win32":
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
        return path
    script = path.with_name(f".{path.name}.py")
    script.write_text(text, encoding="utf-8")
    return python_program(path, script, plays=path)


# The one of Git on Windows, which brings the usual small programs with it.
SHELL = r"C:\Program Files\Git\bin\sh.exe" if sys.platform == "win32" else "/bin/sh"


def shell_program(path: Path, body: str) -> Path:
    """A script of the shell that starts by itself."""
    if sys.platform != "win32":
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
        return path
    script = path.with_name(f".{path.name}.sh")
    script.write_text(f"{body}\n", encoding="utf-8", newline="\n")
    starter = path.with_name(f".{path.name}.py")
    starter.write_text(
        f"import subprocess, sys\nsys.exit(subprocess.run([{SHELL!r}, {script.as_posix()!r}, *sys.argv[1:]]).returncode)\n",
        encoding="utf-8",
    )
    return python_program(path, starter)


def path_with(programs: Path) -> str:
    """Where programs are looked for: first these, then Git, and nothing else that somebody has installed."""
    git = Path(shutil.which("git") or "/usr/bin/git").parent if sys.platform != "win32" else Path(SHELL).parent
    rest = [Path(os.environ["SystemRoot"], "System32")] if sys.platform == "win32" else ["/usr/bin", "/bin"]
    return os.pathsep.join(map(str, (programs, git, *rest)))


def take_away(program: Path) -> None:
    """Windows keeps the file of a program that still runs, but lets it have another name, as installers do."""
    if sys.platform != "win32":
        program.unlink(missing_ok=True)
    elif program.exists():
        program.rename(program.with_name(f".{program.stem}.{time.monotonic_ns()}.old"))


def there(program: Path) -> Path:
    """The file that a stand-in for this program is in."""
    return program.with_name(f"{program.name}.exe") if sys.platform == "win32" and program.suffix != ".exe" else program


def private(folder: Path, mode: int = 0o700) -> bool:
    """Whether only this person can open it. Windows has no such bits, but it can be asked who may."""
    from support.rights import has_rights

    return has_rights(folder, mode)
