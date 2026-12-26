"""Finds the agents' programs and gives them the surroundings they expect.

An app started from the Dock has a short PATH and nothing of what the person set up in their
shell. The agents need more: node for some, and the tools of the project for all of them.

Who has only an app of a maker may have the program as well, inside that app.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import signal
from dataclasses import dataclass
from pathlib import Path

_USUAL_FOLDERS = (
    "~/.local/bin",
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "~/.bun/bin",
    "~/.volta/bin",
    "~/.npm-global/bin",
    "~/.cargo/bin",
    "~/.claude/local",
)
_SYSTEM_FOLDERS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
_KNOWN_SHELLS = {"zsh", "bash", "fish", "sh"}

# For the tests: the one folder in which agents, their apps and `open` are looked for. So nothing
# that is installed here can be started by accident.
_ONLY_IN = "HYPERGRAVITY_AGENTS_IN"

_APP_FOLDERS = ("/Applications", "~/Applications")
_IN_APPS = {
    "codex": (("ChatGPT", "Contents/Resources/codex-cli/bin/codex"),),
    "agy": (("Gemini", "Contents/Helpers/agy"),),
}
# Where it was until September 2026. What lies there is too old for us, and it is never started: the
# maker has taken back the signature of some of these, and macOS may then warn about malware
# (github.com/openai/codex, issues 48052, 48214 and 49450).
_FORMERLY_IN_APPS = {
    "codex": (("ChatGPT", "Contents/Resources/codex"), ("Codex", "Contents/Resources/codex")),
}
_MARK = "__HYPERGRAVITY_PATH__"

_login_path: str | None = None
_login_path_lock = asyncio.Lock()


async def _ask_shell_for_path() -> str:
    """The PATH the person has in Terminal. Empty if their shell does not say it in time."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    if Path(shell).name not in _KNOWN_SHELLS or not Path(shell).exists():
        return ""
    try:
        proc = await asyncio.create_subprocess_exec(
            shell,
            "-ilc",
            # A program says it, because fish writes and joins its folders in its own way.
            f"printf {_MARK}; /usr/bin/printenv PATH; printf {_MARK}",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 6)
    except BaseException as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        await proc.wait()
        if not isinstance(exc, TimeoutError):
            raise
        return ""
    parts = out.decode("utf-8", "replace").split(_MARK)
    return parts[1].strip() if len(parts) >= 3 else ""


def _node_folders() -> list[str]:
    """Where nvm keeps programs, the newest node first."""

    def number(path: Path) -> tuple[int, ...]:
        return tuple(int(n) for n in re.findall(r"\d+", path.name))

    root = Path("~/.nvm/versions/node").expanduser()
    try:
        versions = sorted((p for p in root.iterdir() if p.is_dir()), key=number, reverse=True)
    except OSError:
        return []
    return [str(p / "bin") for p in versions]


async def search_path() -> str:
    """All folders to look in: what the shell says first, then the usual ones."""
    global _login_path
    async with _login_path_lock:
        if _login_path is None:
            _login_path = await _ask_shell_for_path()
    folders = [
        *_login_path.split(":"),
        *os.environ.get("PATH", "").split(":"),
        *(str(Path(f).expanduser()) for f in _USUAL_FOLDERS),
        *_node_folders(),
        *_SYSTEM_FOLDERS,
    ]
    seen: dict[str, None] = {}
    for folder in folders:
        if folder.startswith("/"):
            seen.setdefault(folder)
    return ":".join(seen)


def has_agents_override() -> bool:
    """Whether agent discovery is pinned to `HYPERGRAVITY_AGENTS_IN`."""
    return _ONLY_IN in os.environ


def forget_search_path() -> None:
    """Ask the shell again next time, for a program that was installed meanwhile."""
    global _login_path
    _login_path = None


def find_program(name: str, path: str) -> str | None:
    if not name or "/" in name or name in (".", ".."):
        return None
    for folder in path.split(":"):
        if not folder:
            continue
        candidate = Path(folder) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


@dataclass(frozen=True)
class Place:
    """Where a program of an agent is."""

    program: str
    # The app of the maker that it is part of, such as "ChatGPT".
    app: str | None = None


def _in_apps(table: dict[str, tuple[tuple[str, str], ...]], name: str) -> list[Place]:
    only = os.environ.get(_ONLY_IN)
    folders = [f for f in only.split(":") if f] if only is not None else list(_APP_FOLDERS)
    return [
        Place(str(program), app)
        for app, inside in table.get(name, ())
        for folder in folders
        if (program := Path(folder).expanduser() / f"{app}.app" / inside).is_file()
        and os.access(program, os.X_OK)
    ]


def find_places(name: str, path: str) -> list[Place]:
    """Every copy that could be used, the one to prefer first: the search path, then the apps."""
    in_apps = {Path(place.program).resolve(): place for place in _in_apps(_IN_APPS, name)}
    never = {Path(place.program).resolve() for place in _in_apps(_FORMERLY_IN_APPS, name)}
    places: dict[Path, Place] = {}
    only = os.environ.get(_ONLY_IN)
    search = only if only is not None else path
    for folder in search.split(":"):
        if not folder:
            continue
        if program := find_program(name, folder):
            # An app can also have put itself on the search path, with a link.
            real = Path(program).resolve()
            places.setdefault(real, Place(program, in_apps[real].app if real in in_apps else None))
    for real, place in in_apps.items():
        places.setdefault(real, place)
    return [place for real, place in places.items() if real in in_apps or real not in never]


def find_old_app(name: str) -> str | None:
    """An app of the maker that is too old to have a program for us."""
    return next((place.app for place in _in_apps(_FORMERLY_IN_APPS, name)), None)


def marks_of(name: str, path: str) -> tuple[tuple[str, int, int], ...]:
    """Something else as soon as a copy is added, replaced or removed. Only looks at the files."""
    places = [*find_places(name, path), *_in_apps(_FORMERLY_IN_APPS, name)]
    marks = []
    for place in places:
        try:
            about = os.stat(place.program)
        except OSError:
            continue
        # An installer can keep the old date of a file. When it came onto this disk stays true.
        marks.append((place.program, about.st_ino, about.st_ctime_ns))
    return tuple(marks)


def opener() -> str | None:
    """The program that opens a page in the browser of this Mac."""
    only = os.environ.get(_ONLY_IN)
    return find_program("open", only if only is not None else "/usr/bin")


def typed(place: Place, *arguments: str) -> str:
    """What the person types in Terminal to start it. The name is enough if their shell knows it."""
    name = Path(place.program).name
    is_known = find_program(name, _login_path or "") == place.program
    return shlex.join([name if is_known else place.program, *arguments])


def surroundings(path: str) -> dict[str, str]:
    """The environment for an agent: ours, without what belongs to us or to another agent."""
    inside_agent = "CLAUDECODE" in os.environ
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if key.startswith(("HYPERGRAVITY_", "PYTHON", "CLAUDE_CODE_", "CLAUDE_AGENT_")):
            continue
        if key in ("CLAUDECODE", "VIRTUAL_ENV", "CLAUDE_EFFORT", "CLAUDE_PID"):
            continue
        # Set by the agent that started this helper, and meant for itself only.
        if inside_agent and key.startswith(("ANTHROPIC_", "CLAUDE", "CODEX_", "MCP_")):
            continue
        env[key] = value
    env["PATH"] = path
    # Without a language some programs write other characters than UTF-8.
    env.setdefault("LANG", "en_US.UTF-8")
    return env
